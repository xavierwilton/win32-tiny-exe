#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
pe_attrib.py — PE 静态字节归属账单 v0

把一个 .exe 的每个字节归到六类：我的代码 / CRT / 标准库 / 异常与安全 / 资源 / 未知。
只吃静态事实：PE 头与节表、导入表、重定位表、x64 的 .pdata 异常表、
可选的 ld map（gcc -Wl,-Map=xx.map：哪个 .o / 哪个 .a 成员贡献了哪段字节）、
可选的 --twin（与 map 对应的未 strip 构建：取符号名与函数起止）、
以及 --all-user（声明整个镜像都是手写汇编，FASM 这类无符号构建）。

三种依据口径，写在每一行里，不混：
  实测 = 从这份 exe 自己的结构直接读出
  推定 = 从同源码构建的函数序列 / 数据块移栽过来，命中情况写在口径行
  折算 = 只剩比例可用时的按比例分配（最弱，绝不冒充实测）

不做：运行时 hook、启动时序、编译器优化理由推断。
红线：拿不到的归属一律进"未知"，并逐条列明是哪一段、为什么，不编造。

用法：
  python pe_attrib.py report --exe A.exe --all-user --html a.html
  python pe_attrib.py report --exe B.exe --map twin.map --twin twin.exe --html b.html
  python pe_attrib.py delta --a A.exe --all-user-a --b B.exe --map-b twin.map --twin-b twin.exe --html d.html

自检：六类相加必须等于文件字节数；明细段必须无重叠、无空洞地盖满整个文件，否则直接退出。
"""

import argparse, hashlib, html as _h, json, os, re, struct

BUCKETS = ["我的代码", "CRT", "标准库", "异常与安全", "资源", "未知"]
DATA_SECS = (".text", ".code", ".data", ".rdata", ".rodata")
EXC_SECS = (".pdata", ".xdata", ".eh_frame", ".gcc_except_table")
COLOR = {"我的代码": "#2b7a4b", "CRT": "#c46a1b", "标准库": "#7a3ca8",
         "异常与安全": "#b03a48", "资源": "#2f6fa8", "未知": "#888"}

# ---------------------------------------------------------------- 工具

def dw(s):
    """终端显示宽度：CJK 算两列。"""
    w = 0
    for ch in str(s):
        o = ord(ch)
        w += 2 if (0x1100 <= o <= 0x115F or 0x2E80 <= o <= 0xA4CF or 0xAC00 <= o <= 0xD7A3
                   or 0xF900 <= o <= 0xFAFF or 0xFE30 <= o <= 0xFE4F or 0xFF00 <= o <= 0xFF60
                   or 0xFFE0 <= o <= 0xFFE6) else 1
    return w

def pad(s, n):
    s = str(s); return s + " " * max(0, n - dw(s))

def lpad(s, n):
    s = str(s); return " " * max(0, n - dw(s)) + s

def pct(a, b):
    return 0.0 if not b else a * 100.0 / b

def cstr(buf, off):
    if off is None or off < 0 or off >= len(buf):
        return "?"
    end = buf.find(b"\0", off)
    return buf[off:end if end >= 0 else len(buf)].decode("latin1")

def match_subseq(big, seq, need_unique=False):
    """在 big 里找与 seq 完全相同的连续片段：命中返回起点，没有 -1，多处命中且要求唯一时 -2。"""
    L = len(seq)
    if not L or L > len(big):
        return -1
    hits = [i for i in range(len(big) - L + 1) if big[i:i + L] == seq]
    if not hits:
        return -1
    return -2 if (need_unique and len(hits) > 1) else hits[0]

# ---------------------------------------------------------------- PE 解析

class Sec:
    __slots__ = ("name", "vsize", "va", "rawsize", "ptr")
    def __init__(self, name, vsize, va, rawsize, ptr):
        self.name, self.vsize, self.va, self.rawsize, self.ptr = name, vsize, va, rawsize, ptr

DIRS = ["export", "import", "resource", "exception", "security", "basereloc", "debug", "arch",
        "globalptr", "tls", "loadcfg", "boundimport", "iat", "delayimport", "clr", "reserved"]

class PE:
    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            self.b = b = f.read()
        self.size = len(b)
        self.sha256 = hashlib.sha256(b).hexdigest()
        e = struct.unpack_from("<I", b, 0x3C)[0]
        if b[e:e + 4] != b"PE\0\0":
            raise SystemExit("不是 PE 文件: " + path)
        coff = e + 4
        (self.machine, self.nsec, self.timestamp, self.psym, self.nsym,
         optsz, self.chars) = struct.unpack_from("<HHIIIHH", b, coff)
        opt = coff + 20
        self.magic = struct.unpack_from("<H", b, opt)[0]
        self.pe64 = self.magic == 0x20B
        self.image_base = struct.unpack_from("<Q" if self.pe64 else "<I", b, opt + 24)[0]
        self.subsystem = struct.unpack_from("<H", b, opt + 68)[0]
        dd = opt + (112 if self.pe64 else 96)
        self.dirs = {n: struct.unpack_from("<II", b, dd + 8 * i) for i, n in enumerate(DIRS)}
        self.secs = []
        st = opt + optsz
        for i in range(self.nsec):
            o = st + 40 * i
            nm = b[o:o + 8].rstrip(b"\0").decode("latin1")
            self.secs.append(Sec(nm, *struct.unpack_from("<IIII", b, o + 8)))
        self.hdr_end = st + 40 * self.nsec

    def rva2off(self, rva):
        s = self.sec_of_rva(rva)
        return None if (s is None or not s.rawsize) else s.ptr + (rva - s.va)

    def sec_of_rva(self, rva):
        for s in self.secs:
            if s.va <= rva < s.va + max(s.vsize, s.rawsize):
                return s
        return None

    def imports(self):
        va = self.dirs["import"][0]
        if not va:
            return []
        out, o = [], self.rva2off(va)
        step, fmt, top = (8, "<Q", 1 << 63) if self.pe64 else (4, "<I", 1 << 31)
        while o is not None and o + 20 <= self.size and self.b[o:o + 20] != b"\0" * 20:
            oft, _ts, _fc, name_rva, ft = struct.unpack_from("<IIIII", self.b, o)
            dll = cstr(self.b, self.rva2off(name_rva)) if name_rva else "?"
            fns, t = [], self.rva2off(oft or ft)
            while t is not None and t + step <= self.size:
                v = struct.unpack_from(fmt, self.b, t)[0]
                if not v:
                    break
                if v & top:
                    fns.append("#%d" % (v & 0xFFFF))
                else:
                    fo = self.rva2off((v & (top - 1)) + 2)
                    fns.append(cstr(self.b, fo) if fo else "?")
                t += step
            out.append((dll, fns))
            o += 20
        return out

    def pdata_funcs(self):
        """x64 异常表 -> 每个函数的确切起止 [(rva, size)]，升序。"""
        va, sz = self.dirs["exception"]
        o = self.rva2off(va) if (self.pe64 and va) else None
        if o is None:
            return []
        out = []
        for i in range(sz // 12):
            beg, end, _u = struct.unpack_from("<III", self.b, o + 12 * i)
            if beg and end > beg:
                out.append((beg, end - beg))
        return sorted(out)

    def coff_names(self):
        """未 strip 的 exe 自带 COFF 符号表 -> {rva: name}；-s 之后就空。"""
        if not self.psym or not self.nsym:
            return {}
        b, out, strtab = self.b, {}, self.psym + 18 * self.nsym
        i = 0
        while i < self.nsym:
            o = self.psym + 18 * i
            raw = b[o:o + 8]
            val, secnum, _typ, cls, naux = struct.unpack_from("<IhHBB", b, o + 8)
            nm = cstr(b, strtab + struct.unpack_from("<I", raw, 4)[0]) \
                if raw[:4] == b"\0\0\0\0" else raw.rstrip(b"\0").decode("latin1")
            if cls in (2, 3) and 0 < secnum <= len(self.secs) and val:
                out.setdefault(self.secs[secnum - 1].va + val, nm)   # Value 是节内偏移
            i += 1 + naux
        return out

# ---------------------------------------------------------------- ld map

RE_SEC = re.compile(r"^(\.\S+)\s+0x([0-9a-fA-F]+)\s+0x([0-9a-fA-F]+)\s*$")
RE_CON = re.compile(r"^\s(\.\S+)\s+0x([0-9a-fA-F]+)\s+0x([0-9a-fA-F]+)\s+(\S.*?)\s*$")
RE_FILL = re.compile(r"^\s\*fill\*\s+0x([0-9a-fA-F]+)\s+0x([0-9a-fA-F]+)")
RE_SYM = re.compile(r"^\s+0x([0-9a-fA-F]+)\s+(\S+)\s*$")

class MapFile:
    def __init__(self, path):
        self.path = path
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
        start = next((i for i, ln in enumerate(lines)
                      if ln.startswith("Linker script and memory map")), 0)
        self.contribs, self.fills, self.sec_total, self.syms = {}, {}, {}, []
        cur = None
        for ln in lines[start:]:
            m = RE_SEC.match(ln)
            if m:
                cur = m.group(1)
                self.sec_total[cur] = int(m.group(3), 16)
                self.contribs.setdefault(cur, []); self.fills.setdefault(cur, [])
                continue
            m = RE_FILL.match(ln)
            if m and cur:
                self.fills.setdefault(cur, []).append((int(m.group(1), 16), int(m.group(2), 16)))
                continue
            m = RE_CON.match(ln)
            if m:
                cur = m.group(1)
                if "=" not in m.group(4) and not m.group(4).startswith("*("):
                    self.contribs.setdefault(cur, []).append(
                        (int(m.group(2), 16), int(m.group(3), 16), m.group(4)))
                continue
            m = RE_SYM.match(ln)
            if m and cur and " = " not in ln:
                self.syms.append((int(m.group(1), 16), m.group(2)))

# ---------------------------------------------------------------- 出身分类

CRT_LIBS = {"libmingw32.a", "libmingwex.a", "libmsvcrt.a", "libucrt.a", "libucrtbase.a",
            "libucrt_extras.a", "libmingw32_ext.a", "libmsvcrt-os.a", "libucrt-os.a"}
EXC_LIBS = {"libgcc_eh.a", "libgcc_s.a"}
STD_LIBS = {"libstdc++.a", "libc++.a", "libc++abi.a"}

def split_obj(obj):
    m = re.search(r"([^/\\()]+\.a)\(([^)]*)\)\s*$", obj)
    return (m.group(1).lower(), m.group(2).lower(), True) if m \
        else (re.split(r"[\\/]", obj)[-1].lower(), "", False)

def classify(obj, import_dlls):
    """map 里的一条贡献来自谁 -> (六类之一, 细标签)"""
    lib, member, in_archive = split_obj(obj)
    if lib == "default-manifest.o":
        return "资源", "链接器塞进来的默认清单"
    if not in_archive:
        return ("CRT", "启动/退出胶水 " + lib) if lib.startswith("crt") \
            else ("我的代码", "用户目标文件 " + lib)
    if lib in STD_LIBS or member.startswith("libstdc++"):
        return "标准库", lib + "(" + member + ")"
    if lib in EXC_LIBS:
        return "异常与安全", lib + "(" + member + ")"
    if lib in CRT_LIBS:
        return "CRT", lib + "(" + member + ")"
    stem = lib[:-2] if lib.endswith(".a") else lib
    cand = (stem[3:] if stem.startswith("lib") else stem)
    cand = cand[:-4] if cand.endswith(".dll") else cand
    if stem in import_dlls or cand in import_dlls:
        return "未知", "系统API导入桩 " + lib + "(" + member + ")"
    return "未知", "未识别静态库 " + lib + "(" + member + ")"

def import_dll_set(pe):
    s = set()
    for dll, _ in pe.imports():
        d = dll.lower()
        d = d[:-4] if d.endswith(".dll") else d
        s.add(d); s.add(d.split("-")[0])
    return s

def short_obj(obj):
    if not obj:
        return "?"
    m = re.search(r"([^/\\()]+\.a\([^)]*\))\s*$", obj)
    return m.group(1) if m else re.split(r"[\\/]", obj)[-1]

def obj_at(mp, pe, rva):
    """rva 落在哪个 map 贡献段（按所在节匹配，跨节不混）。"""
    sec = pe.sec_of_rva(rva)
    if not sec:
        return None
    for a, sz, o in mp.contribs.get(sec.name, []):
        if a - pe.image_base <= rva < a - pe.image_base + sz:
            return o
    return None

def twin_func_census(mp, twin, import_dlls):
    """孪生的每个函数：(rva, size, name, 所属对象, 是否我的)"""
    names = twin.coff_names()
    cs = [(a - twin.image_base, s) for a, s, o in mp.contribs.get(".text", [])
          if s and classify(o, import_dlls)[0] == "我的代码"]
    lo = min(a for a, _ in cs) if cs else None
    hi = max(a + s for a, s in cs) if cs else None
    rows = []
    for b0, sz in twin.pdata_funcs():
        nm = names.get(b0, "?")
        if nm[:1] in (".", "$"):
            nm = "?"                     # 节符号，不是函数名
        rows.append((b0, sz, nm, obj_at(mp, twin, b0), bool(lo is not None and lo <= b0 < hi)))
    return rows

def user_blocks(mp, twin, import_dlls):
    """map+twin -> (我的 .text 函数序列 [(rva,size,name)], 我的各节贡献段 {sec:[(rva,size)]})"""
    per = {}
    for sec, cs in mp.contribs.items():
        for a, s, o in cs:
            if s and classify(o, import_dlls)[0] == "我的代码":
                per.setdefault(sec, []).append((a - twin.image_base, s))
    cs = per.get(".text", [])
    if not cs:
        return [], per
    lo, hi = min(a for a, _ in cs), max(a + s for a, s in cs)
    names = twin.coff_names()
    funcs = [(b0, sz, names.get(b0, "?")) for b0, sz in twin.pdata_funcs() if lo <= b0 < hi]
    return sorted(funcs), per

# ---------------------------------------------------------------- 账单

class Ledger:
    def __init__(self, pe):
        self.pe, self.spans, self.note = pe, [], []

    def add(self, off, size, sec, bucket, sub, basis):
        if size > 0:
            self.spans.append((off, size, sec, bucket, sub, basis))

    def check(self):
        cur = 0
        for off, size, *_ in sorted(self.spans):
            if off != cur:
                raise SystemExit("自检失败：明细不连续 off=%d 期望 %d" % (off, cur))
            cur += size
        if cur != self.pe.size:
            raise SystemExit("自检失败：明细覆盖 %d != 文件 %d B" % (cur, self.pe.size))
        if sum(self.totals().values()) != self.pe.size:
            raise SystemExit("自检失败：六类合计 != 文件字节数")

    def totals(self):
        t = dict((b, 0) for b in BUCKETS)
        for _, size, _, b, _, _ in self.spans:
            t[b] += size
        return t

    def basis_totals(self):
        t = {}
        for _, size, _, b, _, basis in self.spans:
            t.setdefault(b, {}).setdefault(basis, 0)
            t[b][basis] += size
        return t

    def by_section(self):
        d = {}
        for _, size, sec, b, _, _ in self.spans:
            d.setdefault(sec, dict((x, 0) for x in BUCKETS))
            d[sec][b] += size
        return d

    def by_sublabel(self, bucket):
        d = {}
        for _, size, _, b, sub, _ in self.spans:
            if b == bucket:
                d[sub] = d.get(sub, 0) + size
        return d

    def by_func(self):
        """函数级 span，顺便给出 RVA。"""
        out = []
        for off, size, sec, b, sub, _ in self.spans:
            if sub.startswith("F:"):
                s = next((x for x in self.pe.secs if x.name == sec), None)
                out.append((s.va + (off - s.ptr) if s else off, size, sec, b, sub))
        return out

def is_import_thunk(pe, rva, size):
    """函数体是不是 jmp [rip+disp] 且跳进 .idata —— 导入桩，实测不是猜。"""
    off = pe.rva2off(rva)
    if off is None or size < 6:
        return False
    d = pe.b[off:off + size]
    if d[0] != 0xFF or d[1] != 0x25:
        return False
    tgt = (rva + 6 + struct.unpack_from("<i", d, 2)[0]) if pe.pe64 \
        else struct.unpack_from("<I", d, 2)[0] - pe.image_base
    s = pe.sec_of_rva(tgt)
    return bool(s and s.name == ".idata")

def add_text_by_funcs(led, pe, sec, ui_funcs):
    """用孪生的"我的函数尺寸串"在目标 .text 的函数序列里定位，逐函数落位。"""
    tf = pe.pdata_funcs()
    if not tf:
        return False
    idx = match_subseq([sz for _, sz in tf], [sz for _, sz, _ in ui_funcs], need_unique=True)
    if idx < 0:
        return False
    used = min(sec.vsize, sec.rawsize)
    cur = sec.va
    for i, (rva, size) in enumerate(tf):
        if rva > cur:
            led.add(sec.ptr + cur - sec.va, rva - cur, sec.name, "未知", "函数间对齐填充", "实测")
        if idx <= i < idx + len(ui_funcs):
            led.add(sec.ptr + rva - sec.va, size, sec.name, "我的代码",
                    "F:" + ui_funcs[i - idx][2], "推定")
        elif is_import_thunk(pe, rva, size):
            led.add(sec.ptr + rva - sec.va, size, sec.name, "未知", "F:导入桩", "实测")
        else:
            led.add(sec.ptr + rva - sec.va, size, sec.name, "CRT", "F:库函数（无符号名）", "推定")
        cur = rva + size
    if cur < sec.va + used:
        led.add(sec.ptr + cur - sec.va, sec.va + used - cur, sec.name, "未知", "函数区尾部填充", "实测")
    return True

def add_map_spans(led, pe, mp, sec, import_dlls):
    """map 就是这份 exe 的构建：按地址直接落位。"""
    items = [(a - pe.image_base, sz, o) for a, sz, o in mp.contribs.get(sec.name, []) if sz]
    items += [(a - pe.image_base, sz, "<fill>") for a, sz in mp.fills.get(sec.name, [])]
    items.sort()
    used = min(sec.vsize, sec.rawsize)
    cur = sec.va
    for rva, size, obj in items:
        if rva > cur:
            led.add(sec.ptr + cur - sec.va, rva - cur, sec.name, "未知", "节内空隙（map 未覆盖）", "实测")
        if obj == "<fill>":
            led.add(sec.ptr + rva - sec.va, size, sec.name, "未知", "节内对齐填充（*fill*）", "实测")
        else:
            b, sub = classify(obj, import_dlls)
            led.add(sec.ptr + rva - sec.va, size, sec.name, b, sub, "实测")
        cur = max(cur, rva + size)
    if cur < sec.va + used:
        led.add(sec.ptr + cur - sec.va, sec.va + used - cur, sec.name, "未知", "节内空隙（map 未覆盖）", "实测")

def add_abs_share(led, pe, sec, twin, blob_rva, nbytes):
    """把孪生里"我的"那段数据整块搬到本 exe：先找逐字节命中，找不到才按节首假设。"""
    used = min(sec.vsize, sec.rawsize)
    mine = min(nbytes, used)
    off, basis = sec.ptr, "推定"
    to = twin.rva2off(blob_rva) if twin is not None else None
    if to is not None and len(twin.b[to:to + mine]) == mine:
        i = pe.b.find(twin.b[to:to + mine], sec.ptr, sec.ptr + used)
        if i >= 0:
            off, basis = i, "实测"
    if off > sec.ptr:
        led.add(sec.ptr, off - sec.ptr, sec.name, "CRT", "库数据（在我的数据之前）", basis)
    led.add(off, mine, sec.name, "我的代码",
            "用户数据（从孪生移栽，%s）" % ("原样命中" if basis == "实测" else "位置未定"), basis)
    tail = sec.ptr + used - (off + mine)
    if tail > 0:
        led.add(off + mine, tail, sec.name, "CRT", "库数据（在我的数据之后）", "推定")
    return basis

def add_scaled(led, pe, mp, sec, import_dlls):
    """最弱口径：按 map 的桶占比折算（最大余数法，保证合计等于节字节数）。"""
    used = min(sec.vsize, sec.rawsize)
    agg = {}
    for a, sz, o in mp.contribs.get(sec.name, []):
        if sz:
            b, _ = classify(o, import_dlls)
            agg[b] = agg.get(b, 0) + sz
    for a, sz in mp.fills.get(sec.name, []):
        agg["未知"] = agg.get("未知", 0) + sz
    tot = sum(agg.values())
    if not tot:
        led.add(sec.ptr, used, sec.name, "未知", "map 中该节无内容", "未知")
        return
    q = [(b, agg[b] * used / tot) for b in BUCKETS if agg.get(b)]
    base = {b: int(x) for b, x in q}
    order = sorted(q, key=lambda kv: -(kv[1] - int(kv[1])))
    for i in range(used - sum(base.values())):
        base[order[i % len(order)][0]] += 1
    off = sec.ptr
    for b, n in sorted(base.items(), key=lambda kv: -kv[1]):
        led.add(off, n, sec.name, b, "按 map 占比折算", "折算")
        off += n

def build_ledger(pe, mp=None, all_user=False, twin=None):
    import_dlls = import_dll_set(pe)
    led = Ledger(pe)
    ui_funcs, ui_sec = [], {}
    if mp and twin:
        ui_funcs, ui_sec = user_blocks(mp, twin, import_dlls)

    led.add(0, pe.hdr_end, "<header>", "未知", "PE 头 + 节表", "实测")
    prev = pe.hdr_end
    for s in sorted([x for x in pe.secs if x.rawsize], key=lambda x: x.ptr):
        if s.ptr > prev:
            led.add(prev, s.ptr - prev, "<gap>", "未知", "节间对齐空隙", "实测")
        used, nm = min(s.vsize, s.rawsize), s.name
        if nm in DATA_SECS:
            if mp and mp.contribs.get(nm):
                if mp.sec_total.get(nm) == s.rawsize:
                    add_map_spans(led, pe, mp, s, import_dlls)
                    led.note.append("%s：map 与本 exe 字节数一致(%d)，按地址落位（实测）" % (nm, s.rawsize))
                elif nm == ".text" and ui_funcs and add_text_by_funcs(led, pe, s, ui_funcs):
                    led.note.append(".text：map 与本 exe 不同(%d vs %d)，改用函数序列匹配——我的 %d 个函数"
                                    "尺寸串与孪生完全一致且唯一命中，按 .pdata 逐函数落位（推定，函数起止实测）"
                                    % (mp.sec_total.get(nm), s.rawsize, len(ui_funcs)))
                elif ui_sec.get(nm):
                    rva, sz = max(ui_sec[nm], key=lambda x: x[1])
                    basis = add_abs_share(led, pe, s, twin, rva, sz)
                    led.note.append("%s：取孪生里我这块最大的一段 %d B；%s" % (nm, sz,
                                    "逐字节命中本 exe（实测）" if basis == "实测"
                                    else "未原样命中，只保证总量、位置按节首假设（推定）"))
                else:
                    add_scaled(led, pe, mp, s, import_dlls)
                    led.note.append("%s：按 map 桶占比折算（折算）" % nm)
            elif all_user:
                led.add(s.ptr, used, nm, "我的代码", "手写汇编/数据（无符号构建）", "实测")
            else:
                led.add(s.ptr, used, nm, "未知", "无符号信息，无法归属", "未知")
        elif nm in EXC_SECS:
            led.add(s.ptr, used, nm, "异常与安全", "编译器生成的展开/异常元数据", "实测")
        elif nm == ".idata":
            led.add(s.ptr, used, nm, "未知", "导入表 + IAT（链接器/汇编器生成）", "实测")
        elif nm == ".reloc":
            led.add(s.ptr, used, nm, "未知", "基址重定位表（链接器生成）", "实测")
        elif nm == ".rsrc":
            led.add(s.ptr, used, nm, "资源", "资源节", "实测")
        elif nm == ".tls":
            led.add(s.ptr, used, nm, "CRT", "TLS 目录", "实测")
        else:
            led.add(s.ptr, used, nm, "未知", "未纳入规则的节", "未知")
        if s.rawsize > used:
            led.add(s.ptr + used, s.rawsize - used, nm, "未知", "节尾对齐填充", "实测")
        prev = s.ptr + s.rawsize
    if prev < pe.size:
        led.add(prev, pe.size - prev, "<tail>", "未知", "文件尾部附加数据", "实测")
    led.check()
    return led

# ---------------------------------------------------------------- 文本报告

def report_text(pe, led, mp=None, twin=None, all_user=False):
    tot, bt = led.totals(), led.basis_totals()
    L = ["=" * 96,
         "文件      : %s" % pe.path,
         "大小      : %d B    SHA256: %s" % (pe.size, pe.sha256),
         "格式      : %s %s subsystem=%d 节=%d 导入DLL=%d"
         % ("PE32+" if pe.pe64 else "PE32",
            {0x8664: "x86-64", 0x14C: "i386"}.get(pe.machine, hex(pe.machine)),
            pe.subsystem, pe.nsec, len(pe.imports()))]
    if mp:
        L.append("map       : %s" % mp.path)
    if twin:
        L.append("孪生 exe  : %s（只为取符号名与函数序列，不是本文件的构建）" % twin.path)
    if all_user:
        L.append("声明      : --all-user，数据/代码节内容按手写汇编计")
    L.append("-" * 96)
    L.append("%s%s%s%s" % (pad("类别", 12), lpad("字节", 9), lpad("占比", 9), " 依据"))
    for b in BUCKETS:
        L.append("%s%s%s  %s" % (pad(b, 12), lpad(tot[b], 9), lpad("%.2f%%" % pct(tot[b], pe.size), 9),
                                 "/".join(sorted(bt.get(b, {}).keys())) or "-"))
    L.append("%s%s%s" % (pad("合计", 12), lpad(sum(tot.values()), 9), lpad("100.00%", 9)))
    L.append("-" * 96)
    L.append("按节：")
    for sec, d in led.by_section().items():
        L.append("  %-10s %s" % (sec, ", ".join("%s=%d" % (b, d[b]) for b in BUCKETS if d[b])))
    L.append("-" * 96)
    L.append("未知的构成（逐条列清，不是黑箱）：")
    for sub, n in sorted(led.by_sublabel("未知").items(), key=lambda kv: -kv[1]):
        L.append("  %8d B  %s" % (n, sub))
    L.append("-" * 96)
    L.append("我没写但存在的符号（实测：导入表）")
    for dll, fns in pe.imports():
        L.append("  %-28s %2d 个  %s" % (dll, len(fns), ", ".join(fns)))
    fn = led.by_func()
    if fn:
        mine = [x for x in fn if x[3] == "我的代码"]
        lib = [x for x in fn if x[3] == "CRT"]
        thu = [x for x in fn if x[3] == "未知"]
        L.append("-" * 96)
        L.append("函数账（.pdata 逐函数，起止实测）：我的 %d 个 / %d B，库函数 %d 个 / %d B，导入桩 %d 个 / %d B"
                 % (len(mine), sum(x[1] for x in mine), len(lib), sum(x[1] for x in lib),
                    len(thu), sum(x[1] for x in thu)))
        for rva, size, _s, _b, sub in mine:
            L.append("   %8d B  RVA 0x%06x  %s" % (size, rva, sub[2:]))
    if twin and mp:
        lib = sorted([r for r in twin_func_census(mp, twin, import_dll_set(pe)) if not r[4]],
                     key=lambda r: -r[1])
        L.append("-" * 96)
        L.append("库函数账（孪生：.pdata 起止 + 符号表 + map 归属，按字节降序）")
        for _rva, sz, nm, obj, _mine in lib[:15]:
            L.append("  %7d B  %-32s %s" % (sz, nm, short_obj(obj)))
        L.append("  库函数共 %d 个 / %d B" % (len(lib), sum(r[1] for r in lib)))
    if led.note:
        L.append("-" * 96)
        L.append("口径：" + "；".join(led.note))
    return "\n".join(L)

# ---------------------------------------------------------------- HTML 报告

CSS = """body{font:14px/1.65 -apple-system,Segoe UI,Microsoft YaHei,sans-serif;margin:26px;color:#222;max-width:1200px}
h1{font-size:20px;margin:0 0 2px}h2{font-size:16px;margin:26px 0 8px;border-left:4px solid #333;padding-left:9px}
table{border-collapse:collapse;margin:8px 0;font-size:13px}th,td{border:1px solid #ddd;padding:4px 10px;text-align:right}
th{background:#f4f4f4}td:first-child,th:first-child{text-align:left}
.bar{height:9px;background:#eee;width:170px;display:inline-block;vertical-align:middle}
.bar>i{display:block;height:100%}.muted{color:#777}code{background:#f6f6f6;padding:1px 4px;border-radius:3px}
details{margin:6px 0}summary{cursor:pointer;color:#0466c8}"""

def report_html(pe, led, mp=None, twin=None, all_user=False, title=None):
    tot, bt = led.totals(), led.basis_totals()
    h = ["<!doctype html><meta charset='utf-8'><title>%s</title><style>%s</style>"
         % (_h.escape(title or "字节归属账单"), CSS),
         "<h1>%s</h1>" % _h.escape(title or ("字节归属账单 — " + os.path.basename(pe.path))),
         "<p class='muted'>%s<br>%d B · SHA256 %s<br>%s %s · 节 %d · 导入 DLL %d%s%s%s</p>"
         % (_h.escape(pe.path), pe.size, pe.sha256, "PE32+" if pe.pe64 else "PE32",
            {0x8664: "x86-64", 0x14C: "i386"}.get(pe.machine, hex(pe.machine)), pe.nsec,
            len(pe.imports()),
            ("<br>map: <code>%s</code>" % _h.escape(mp.path)) if mp else "",
            ("<br>孪生: <code>%s</code>" % _h.escape(twin.path)) if twin else "",
            "<br>--all-user：数据/代码节按手写汇编计" if all_user else ""),
         "<h2>六类账单</h2><table><tr><th>类别</th><th>字节</th><th>占比</th><th>依据</th><th></th></tr>"]
    for b in BUCKETS:
        w = pct(tot[b], pe.size)
        h.append("<tr><td>%s</td><td>%d</td><td>%.2f%%</td><td>%s</td><td>"
                 "<span class='bar'><i style='width:%.1f%%;background:%s'></i></span></td></tr>"
                 % (b, tot[b], w, "/".join(sorted(bt.get(b, {}).keys())) or "-", w, COLOR[b]))
    h.append("<tr><th>合计</th><th>%d</th><th>100.00%%</th><th></th><th></th></tr></table>"
             % sum(tot.values()))
    h.append("<h2>按节</h2><table><tr><th>节</th>%s<th>合计</th></tr>"
             % "".join("<th>%s</th>" % b for b in BUCKETS))
    for sec, d in led.by_section().items():
        h.append("<tr><td>%s</td>%s<td>%d</td></tr>"
                 % (sec, "".join("<td>%s</td>" % (d[b] or "") for b in BUCKETS), sum(d.values())))
    h.append("</table><h2>未知的构成</h2><table><tr><th>原因</th><th>字节</th></tr>")
    for sub, n in sorted(led.by_sublabel("未知").items(), key=lambda kv: -kv[1]):
        h.append("<tr><td>%s</td><td>%d</td></tr>" % (_h.escape(sub), n))
    h.append("</table><h2>我没写但存在的符号（导入表 · 实测）</h2>"
             "<table><tr><th>DLL</th><th>个数</th><th>函数</th></tr>")
    for dll, fns in pe.imports():
        h.append("<tr><td>%s</td><td>%d</td><td style='text-align:left'>%s</td></tr>"
                 % (_h.escape(dll), len(fns), _h.escape(", ".join(fns))))
    h.append("</table>")
    fn = led.by_func()
    if fn:
        mine = [x for x in fn if x[3] == "我的代码"]
        lib = [x for x in fn if x[3] == "CRT"]
        thu = [x for x in fn if x[3] == "未知"]
        h.append("<h2>函数账（.pdata 逐函数）</h2><p>我的 %d 个 / %d B · 库函数 %d 个 / %d B · 导入桩 %d 个 / %d B</p>"
                 "<table><tr><th>函数</th><th>字节</th><th>RVA</th></tr>"
                 % (len(mine), sum(x[1] for x in mine), len(lib), sum(x[1] for x in lib),
                    len(thu), sum(x[1] for x in thu)))
        for rva, size, _s, _b, sub in mine:
            h.append("<tr><td>%s</td><td>%d</td><td>0x%06x</td></tr>" % (_h.escape(sub[2:]), size, rva))
        h.append("</table>")
    h.append("<details><summary>字节明细（%d 段，按文件偏移）</summary><table>"
             "<tr><th>偏移</th><th>字节</th><th>节</th><th>类别</th><th>来源</th><th>依据</th></tr>" % len(led.spans))
    for off, size, sec, b, sub, basis in led.spans:
        h.append("<tr><td>0x%06x</td><td>%d</td><td>%s</td><td>%s</td><td style='text-align:left'>%s</td><td>%s</td></tr>"
                 % (off, size, sec, b, _h.escape(sub), basis))
    h.append("</table></details>")
    if led.note:
        h.append("<h2>口径</h2><p class='muted'>%s</p>" % _h.escape("；".join(led.note)))
    return "\n".join(h)

# ---------------------------------------------------------------- 差值归因

def sec_group(name):
    return {".text": "代码段", ".code": "代码段", ".rdata": "只读常量", ".rodata": "只读常量",
            ".data": "可写数据", ".pdata": "异常元数据", ".xdata": "异常元数据",
            ".eh_frame": "异常元数据", ".idata": "导入表/IAT", ".tls": "TLS", ".reloc": "重定位表",
            ".rsrc": "资源", "<header>": "头/空隙", "<gap>": "头/空隙", "<tail>": "头/空隙"}.get(name, name)

def grouped(led):
    g = {}
    for sec, d in led.by_section().items():
        g[sec_group(sec)] = g.get(sec_group(sec), 0) + sum(d.values())
    return g

def delta_text(ape, aled, bpe, bled, na, nb):
    ta, tb, D = aled.totals(), bled.totals(), ape.size - bpe.size
    L = ["=" * 96, "差值归因： %s %d B  −  %s %d B  =  %+d B" % (na, ape.size, nb, bpe.size, D), "-" * 96,
         "%s%s%s%s%s" % (pad("类别", 12), lpad(na, 14), lpad(nb, 14), lpad("差", 10), lpad("占差值", 10))]
    for b in BUCKETS:
        d = ta[b] - tb[b]
        L.append("%s%s%s%s%s" % (pad(b, 12), lpad(ta[b], 14), lpad(tb[b], 14),
                                 lpad("%+d" % d, 10), lpad("%+.1f%%" % pct(d, D), 10)))
    L.append("%s%s%s%s" % (pad("合计", 12), lpad(sum(ta.values()), 14), lpad(sum(tb.values()), 14),
                           lpad("%+d" % D, 10)))
    L.append("-" * 96)
    L.append("按节（两边节名不同，先按同类归组再相减）：")
    ga, gb = grouped(aled), grouped(bled)
    L.append("%s%s%s%s" % (pad("节组", 12), lpad(na, 14), lpad(nb, 14), lpad("差", 10)))
    for g in sorted(set(ga) | set(gb)):
        L.append("%s%s%s%s" % (pad(g, 12), lpad(ga.get(g, 0), 14), lpad(gb.get(g, 0), 14),
                               lpad("%+d" % (ga.get(g, 0) - gb.get(g, 0)), 10)))
    return "\n".join(L)

def delta_html(ape, aled, bpe, bled, na, nb):
    ta, tb, D = aled.totals(), bled.totals(), ape.size - bpe.size
    h = ["<h2>差值归因</h2><p><b>%s %d B − %s %d B = %+d B</b></p>" % (na, ape.size, nb, bpe.size, D),
         "<table><tr><th>类别</th><th>%s</th><th>%s</th><th>差</th><th>占差值</th></tr>" % (na, nb)]
    for b in BUCKETS:
        d = ta[b] - tb[b]
        h.append("<tr><td>%s</td><td>%d</td><td>%d</td><td>%+d</td><td>%+.1f%%</td></tr>"
                 % (b, ta[b], tb[b], d, pct(d, D)))
    h.append("<tr><th>合计</th><th>%d</th><th>%d</th><th>%+d</th><th>100%%</th></tr></table>"
             % (sum(ta.values()), sum(tb.values()), D))
    ga, gb = grouped(aled), grouped(bled)
    h.append("<h2>按节组差值</h2><table><tr><th>节组</th><th>%s</th><th>%s</th><th>差</th></tr>" % (na, nb))
    for g in sorted(set(ga) | set(gb)):
        h.append("<tr><td>%s</td><td>%d</td><td>%d</td><td>%+d</td></tr>"
                 % (g, ga.get(g, 0), gb.get(g, 0), ga.get(g, 0) - gb.get(g, 0)))
    h.append("</table>")
    return "\n".join(h)

# ---------------------------------------------------------------- 入口

def main():
    ap = argparse.ArgumentParser(description="PE 静态字节归属账单 v0")
    sp = ap.add_subparsers(dest="cmd", required=True)
    r = sp.add_parser("report")
    r.add_argument("--exe", required=True)
    r.add_argument("--map")
    r.add_argument("--twin")
    r.add_argument("--all-user", action="store_true")
    r.add_argument("--html")
    r.add_argument("--json")
    d = sp.add_parser("delta")
    d.add_argument("--a", required=True)
    d.add_argument("--b", required=True)
    d.add_argument("--map-a"); d.add_argument("--twin-a")
    d.add_argument("--map-b"); d.add_argument("--twin-b")
    d.add_argument("--all-user-a", action="store_true")
    d.add_argument("--all-user-b", action="store_true")
    d.add_argument("--html")
    a = ap.parse_args()

    if a.cmd == "report":
        pe = PE(a.exe)
        mp = MapFile(a.map) if a.map else None
        tw = PE(a.twin) if a.twin else None
        led = build_ledger(pe, mp, a.all_user, tw)
        print(report_text(pe, led, mp, tw, a.all_user))
        if a.json:
            with open(a.json, "w", encoding="utf-8") as f:
                json.dump({"exe": pe.path, "size": pe.size, "sha256": pe.sha256,
                           "totals": led.totals(), "spans": [list(x) for x in led.spans]},
                          f, ensure_ascii=False, indent=1)
        if a.html:
            with open(a.html, "w", encoding="utf-8") as f:
                f.write(report_html(pe, led, mp, tw, a.all_user))
        return

    ape, bpe = PE(a.a), PE(a.b)
    na, nb = os.path.basename(ape.path), os.path.basename(bpe.path)
    if na == nb:            # 同名 exe 放在不同目录：用目录名区分
        na = os.path.basename(os.path.dirname(os.path.abspath(ape.path)))
        nb = os.path.basename(os.path.dirname(os.path.abspath(bpe.path)))
    na, nb = na.replace(".exe", ""), nb.replace(".exe", "")
    amap = MapFile(a.map_a) if a.map_a else None
    bmap = MapFile(a.map_b) if a.map_b else None
    atw = PE(a.twin_a) if a.twin_a else None
    btw = PE(a.twin_b) if a.twin_b else None
    aled = build_ledger(ape, amap, a.all_user_a, atw)
    bled = build_ledger(bpe, bmap, a.all_user_b, btw)
    print(delta_text(ape, aled, bpe, bled, na, nb))
    print()
    print(report_text(ape, aled, amap, atw, a.all_user_a))
    print()
    print(report_text(bpe, bled, bmap, btw, a.all_user_b))
    if a.html:
        with open(a.html, "w", encoding="utf-8") as f:
            f.write("<!doctype html><meta charset='utf-8'><style>%s</style><body>%s</body>"
                    % (CSS, "\n".join([report_html(ape, aled, amap, atw, a.all_user_a, "字节归属账单 — " + na),
                                       delta_html(ape, aled, bpe, bled, na, nb),
                                       report_html(bpe, bled, bmap, btw, a.all_user_b, "字节归属账单 — " + nb)])))

if __name__ == "__main__":
    main()
