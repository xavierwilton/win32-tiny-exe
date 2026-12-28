# win32-tiny-exe

一份可复现的证据链：**把同一个 Win32 GUI 程序的 PE 文件，从 26,112 字节压到 13,312 字节**（x86-64，GCC 16.2.0，msvcrt 目标），每一步都给出字节数与 SHA256，每个字节省到了哪里都有账单，走不通的路一条不落地记在负结果清单里。

| 目标 | 字节 | SHA256 |
|---|---|---|
| A 基线（普通 CRT 构建） | 26,112 | `2203A383850CD16DC5798095E117CF490F0315699D9E198F6251044D9AA05EF0` |
| B `--gc-sections` | 24,576 | `AC90349DC7DF6EFEE4A730D96B0098AE6C832C4012D463437016452233CA3198` |
| C freestanding（`-nostartfiles` + 自定义入口） | **13,312** | `171FF97D6A55A49E508C3D2364BFAC47BDDAE1A9E3852391F4A50C7D4203A773` |

`src/MiniPlay.c` 是一个真实可用的托盘音频播放器（源码 20,547 B，SHA256 `2A0E672B7C1E47ECDBB1E0337594510C8CE0AB1087B2E1BFA20431DFA3CD77B5`）。选它做样本，是因为它同时用到托盘、全局热键、MCI 播放、INI 持久化、m3u 解析——不是只画一个窗口的玩具，压下来的数字才说明问题。

---

## 复现方式

需要：Windows x64 + w64devkit 2.12.1（或任何 **msvcrt 目标**、GCC 16.2.0、binutils 2.47.20260726 的 MinGW-w64）。工具链细节见 [`docs/TOOLCHAIN.md`](docs/TOOLCHAIN.md)，**换工具链会改字节数，这是复现成败的关键**。

```powershell
git clone <repo-url>
cd win32-tiny-exe
pwsh -File build.ps1 -Toolchain C:\path\to\w64devkit\bin
```

不传 `-Toolchain` 时用 PATH 里的 `gcc`。脚本一次跑完三个目标，逐行打印字节数与 SHA256，并和上表比对，全部对上退出码 0，任一对不上退出码 1（脚本不会去改记录值）。

字节账单可以重算：`pwsh -File tools/make-bills.ps1 -Toolchain <bin> -Python python`。
负结果可以重跑：`pwsh -File tools/build-negatives.ps1 -Toolchain <bin> [-UcrtToolchain <ucrt-bin>]`。

## 复现结果（本机实测）

两次独立演练，都是「只靠仓库内容重建」，2026-12-29 实测：

一次是仓库目录的干净拷贝（不拷 `out/`、不留 `.git`），一次是**从 GitHub 公开克隆**（`git clone https://github.com/xavierwilton/win32-tiny-exe.git`，匿名、无凭据）到全新临时目录后直接跑 `build.ps1`。两次都是三个目标全部对上、退出码 0：

| 目标 | 期望 | 实测 | 哈希 | 判定 |
|---|---|---|---|---|
| A | 26,112 | 26,112 | `2203A383…05EF0` | 对上 |
| B | 24,576 | 24,576 | `AC90349D…CA3198` | 对上 |
| C | 13,312 | 13,312 | `171FF97D…3A773` | 对上 |

克隆出来的 `src/MiniPlay.c` 实测 SHA256 = `2A0E672B…D77B5`，与记录的源码哈希一致（仓库带 `.gitattributes` 强制 LF 落盘，避免行尾转换改掉源码哈希）。三个目标字节差异 0，哈希差异 0。
另有一组交叉检查：同一份源码用 **UCRT 目标**的 MinGW（同为 GCC 16.2.0）构建，得到 31,232 / 30,208 字节，与 26,112 差 +4,096——说明这个数确实由工具链锁定，而不是源码波动。

## 三个目标分别是什么

三个目标的源码、`-Os`、`-s`、`-mwindows`、`-Wl,--no-insert-timestamp` 完全相同，只有链接配方不同：

**A 基线（26,112 B）**
```
gcc -Os -s -mwindows MiniPlay.c -o MiniPlay_baseline.exe ^
    -lwinmm -lshell32 -lcomdlg32 -luser32 -lgdi32 -Wl,--no-insert-timestamp
```

**B 加段回收（24,576 B，−1,536）**
```
... -Wl,--gc-sections
```
回收掉的是没人引用的只读常量 1,152 B、代码桩 528 B、静态变量 144 B（虚拟合计 −1,824）；账单口径看是 CRT −168、链接器生成 −1,368，落到文件上净 −1,536（512 对齐，不是每一字节都能退掉）。导入函数一个没少（93 个）。

**C freestanding（13,312 B，相对 A −12,800，相对 B −11,264）**
```
gcc -Os -s -mwindows -nostartfiles -Wl,-e,WinMain -Wl,--gc-sections MiniPlay.c ^
    -o MiniPlay_13k.exe -lwinmm -lshell32 -luser32 -lgdi32 -lkernel32 ^
    -Wl,--no-insert-timestamp
```
`-nostartfiles` 拿掉 `crt2.o` 等启动目标，`-Wl,-e,WinMain` 把入口直接指向 `WinMain`，不再经过 `__tmainCRTStartup`。

段级对比（虚拟大小 / 文件占用）：

| 段 | A | B | C |
|---|---|---|---|
| .text | 13,152 / 13,312 | 12,624 / 12,800 | **6,176 / 6,656** |
| .rdata | 4,040 / 4,096 | 2,888 / 3,072 | 1,488 / 1,536 |
| .data | 224 / 512 | 80 / 512 | 16 / 512 |
| .pdata | 732 / 1,024 | 732 / 1,024 | 156 / 512 |
| .xdata | 592 / 1,024 | 592 / 1,024 | 176 / 512 |
| .idata | 3,668 / 4,096 | 3,668 / 4,096 | 2,484 / 2,560 |
| .tls | 16 / 512 | 16 / 512 | 无此段 |
| .reloc | 112 / 512 | 92 / 512 | 无此段 |
| .bss（不占文件） | 274,976 | 274,928 | 274,560 |

## 字节账单

`tools/pe_attrib.py`（纯标准库，751 行）把每个字节归到六类：我的代码 / CRT / 标准库 / 异常与安全 / 资源 / 未知；拿不到的归属一律进「未知」并逐条列明是哪一段、为什么，六类相加必须等于文件字节数，否则脚本直接退出。实跑输出在 `docs/bills/`。

| 类别 | A 26,112 B | C 13,312 B | 变化 |
|---|---|---|---|
| 我的代码 | 7,520（28.80%） | 7,520（56.49%） | **0** |
| CRT | 7,392（28.31%） | 64（0.48%） | −7,328 |
| 异常与安全 | 1,324（5.07%） | 332（2.49%） | −992 |
| 未知（链接器生成） | 9,876（37.82%） | 5,396（40.53%） | −4,480 |
| 合计 | 26,112 | 13,312 | −12,800 |

一句话：**自己写的代码一个字节没动（都是 7,520 B），省下来的 12,800 全部来自 CRT 启动 7,328、异常表 992、链接器开销 4,480。**

C 的「未知」5,396 B 逐条构成：导入表 + IAT 2,484、节尾对齐填充 1,792、PE 头 + 节表 672、节间空隙 352、`libgcc(_chkstk_ms.o)` 64、节内空隙 32。

另外 `docs/bills/fasm-12288-reference.txt` 是一份 12,288 字节的手写汇编对照构建的账单（`--all-user` 口径）。**注意它是 32 位 PE32 构建，与这里的 x64 目标不是同架构**，只能当「同功能不同实现」的旁证，不能拿来做同架构比较。

## 未验证的功能范围

**13,312 字节那一版只做了体积实验，不是可直接投产的配方。** 明确未验证的部分：

- 只观测到进程启动后存活 2 秒（工作集约 10.7 MB），之后被手动结束；
- 托盘图标、托盘菜单、全局热键（Ctrl+Alt+P/N/B/↑/↓）、MCI 播放与自动切曲、m3u 解析、INI 读写、单实例互斥，**全部未测**；
- 没有 CRT 启动代码意味着没有 `__set_app_type` / `_initterm` / `atexit` 链：C 全局构造函数、stdio 初始化、异常展开的运行时支持都不存在。当前源码不用这些，所以能起来；换一份源码直接套这个配方，很可能在别处崩；
- 26,112 与 24,576 两版有完整功能测试记录（`--selftest` 自动切曲、托盘、热键、内存三口径都跑过）。

结论：这是一条**体积证据链**，不是「这样发布你的程序」的建议。

## 入口坑：`-e,WinMain` 的第 4 个参数不是 nCmdShow

正常 CRT 启动里，`__tmainCRTStartup` 会从 `GetStartupInfoW` 取 `wShowWindow` 并作为第 4 个参数（`nCmdShow`）传给 `WinMain`。`-nostartfiles -Wl,-e,WinMain` 把这层彻底去掉后，**没有任何代码填这个参数**，`WinMain` 的第 4 个参数是调用时寄存器里的残留值。

先前证据链里的探针记录：该参数被传成 `-2063200256`，若直接把它喂给 `ShowWindow`，窗口虽然创建了但不可见，`IsWindowVisible` 返回 0。该探针没有在本仓库内重建，这里只作为行为记录。

MiniPlay 自己全程用 `ShowWindow(hwnd, SW_SHOWNA)` 控制可见性，不受影响；但任何把这套配方当模板复用的人，只要照抄「`WinMain(..., int nCmdShow)` 然后 `ShowWindow(h, nCmdShow)`」，就会踩到。

## 省不掉的三项

**1）异常表：文件占 1,024 B**（`.pdata` 512 + `.xdata` 512，内容只有 156 + 176 B）。
x86-64 的函数栈展开信息是强制结构，除非改用 `-fno-asynchronous-unwind-tables` 之类的**编译期**开关——那会同时失去异常展开能力，超出「只改链接配方」的范围，本仓库不采用。这也正是 13,312 与 12,288（32 位汇编版）之间那 1,024 的来历。

**2）PE 硬开销：2,816 B**（512 对齐填充 1,792 + 头/节表 1,024）。
`FileAlignment` 的合法下限是 512。降到 256 / 128 确实能编出 12,032 / 11,776 B，但加载器直接拒绝（见负结果 N7/N8），那是死数字，不是可用的体积。

**3）导入表 2,484 B + 代码 6,176 B。**
导入表是 59 个函数 × (thunk + hint/name) 的代价；再往下砍就得删源码里的 API 调用。彻底不链 CRT（`-nostdlib`）会因 11 个 CRT 符号链接失败（见 N9），那不是配方问题，是源码依赖。

## 负结果清单

全部可复跑：`pwsh -File tools/build-negatives.ps1 -Toolchain <bin> -UcrtToolchain <ucrt-bin>`。字节列为在同一台机器、同一份源码、记录的 w64devkit 工具链上实测。

| ID | 配方（相对基线） | 字节 | 现象 |
|---|---|---|---|
| N1 | `-ffunction-sections -fdata-sections` + `--gc-sections` | **299,008** | 反涨 274,432：274,960 B 的静态缓冲从 `.bss` 被搬进 `.data`，落进文件 |
| N2 | `-O2` 代替 `-Os` | **27,648** | 比 26,112 大 1,536，代码变长 |
| N3 | `--file-alignment,4096 --section-alignment,4096` | **49,152** | 对齐填充放大到 4 KB 粒度，比基线大 23,040 |
| N4 | freestanding + `--disable-reloc-section` | 13,312 | 空转：freestanding 构建里 `.reloc` 已经是 0 字节 |
| N5 | freestanding + `--disable-dynamicbase` | 13,312 | 空转：同上，没有重定位表可省 |
| N6 | freestanding + `--no-seh` | 13,312 | 空转：x64 的 `.pdata/.xdata` 不因这个开关缩减（仍 156/176） |
| N7 | freestanding + `--file-alignment,256` | 12,032 | **加载器拒绝**：`not a valid application for this OS platform` |
| N8 | freestanding + `--file-alignment,128` | 11,776 | 同 N7，仍是非法镜像 |
| N9 | `-nostdlib`，不链 msvcrt | 编不过 | 首个错误：`undefined reference to 'wcsrchr'`；补 `-lgcc` 后仍剩 11 个不同符号（malloc/free/strlen/wcsrchr/wcsncpy/wcscpy/wcslen/_snwprintf/_wcsicmp/__wtoi64/wcschr） |
| N10 | 换 UCRT 目标的 MinGW（GCC 16.2.0），普通构建 | **31,232** | 比基线大 5,120：多 9 个 `api-ms-win-crt-*` 桩 + 默认 manifest + 空 `.eh_frame` |
| N11 | UCRT 目标 + `--gc-sections` | **30,208** | 仍比基线大 4,096，追不平；同配方在此工具链上 `-ffunction-sections` 会到 304,640、`-O2` 到 32,256（可见负结果本身也随工具链浮动） |

另有三个在 freestanding 配方下**确认无效**的常识做法：`--disable-reloc-section`、`--disable-dynamicbase`、`--no-seh` 在 `.reloc` 已被 `-nostartfiles` 顺带清空的镜像上全部空转，字节数一字节不动。缺省把它们当成「优化开关」是浪费一轮构建。

## 这份材料能拿去干什么

**a) 照着给自己程序压体积。** 三个目标脚本都在 `build.ps1` 里，改 `src/MiniPlay.c` 为自己的源码即可；先量基线，再加 `--gc-sections`（通常能吃掉没人引用的常量与代码桩），最后才考虑 freestanding。每一步都有期望字节数做对照，改动的影响可量化。

**b) 拿 `tools/pe_attrib.py` 看自己 exe 的字节去哪了。** 它不是只报「文件多大」，而是把每个字节归到六类并逐条列出「未知」的构成：导入表占多少、对齐填充占多少、PE 头占多少、哪个静态库带进来多少。做减法之前先知道加数在哪，比反复试开关快得多。

**c) 看负结果清单避开已知的死路。** 上面那张表里的 11 条，每条都写清了命令、字节数和失败现象：哪些开关在什么条件下是空转、哪条对齐改动会让加载器直接拒绝、哪类工具链差异会带来固定的 +4 KB。这些结论是按命令重跑验证过的，可以直接用来砍掉自己的待试清单。

## 语言间对照

同一份「画一个 300×200 窗口、300 ms 定时器自退」的 BENCH 基准，在同一台机器上用 C / TinyCC / Zig / Rust / D / Odin / Go / C# 等工具链各建一遍的体积对照，见 [`docs/LANG-BENCH.md`](docs/LANG-BENCH.md)。

那份表只对那个基准成立，不代表语言优劣；不同工具链版本会改字节数。

## 目录结构

```
win32-tiny-exe/
├── README.md                  本文件
├── LICENSE                    MIT（全仓适用）
├── build.ps1                  三个目标：26,112 / 24,576 / 13,312，打印字节与 SHA256
├── src/
│   └── MiniPlay.c             样本程序源码（20,547 B，未删减）
├── tools/
│   ├── pe_attrib.py           六类字节归属账单：report / delta 两个子命令
│   ├── make-bills.ps1         重建 docs/bills/*.txt（自动造孪生 exe 与 ld map）
│   └── build-negatives.ps1    重跑负结果清单里每一条
└── docs/
    ├── TOOLCHAIN.md           工具链完整版本串、目标三元组、binutils，以及为什么必须用这个
    ├── LANG-BENCH.md          跨语言同基准体积对照
    └── bills/                 四份账单的实跑输出（26,112 / 24,576 / 13,312 / 12,288 参考）
```

## 许可

MIT，见 [`LICENSE`](LICENSE)。源码、脚本、`pe_attrib.py`、文档一并适用。

---

# English

A reproducible evidence chain: **compressing one Win32 GUI program's PE from 26,112 bytes to 13,312 bytes** on x86-64 with GCC 16.2.0 (msvcrt target), recording the exact byte count and SHA256 of every step, where every byte went, and every approach that failed.

| target | bytes | SHA256 |
|---|---|---|
| A baseline (plain CRT build) | 26,112 | `2203A383…05EF0` |
| B `--gc-sections` | 24,576 | `AC90349D…CA3198` |
| C freestanding (`-nostartfiles` + custom entry) | **13,312** | `171FF97D…3A773` |

**Reproduce:** `pwsh -File build.ps1 -Toolchain C:\path\to\w64devkit\bin` (w64devkit 2.12.1, GCC 16.2.0, binutils 2.47.20260726, msvcrt). The script prints bytes and hashes for all three targets, compares them with the recorded values, and exits non-zero on any mismatch. Full toolchain identification: [`docs/TOOLCHAIN.md`](docs/TOOLCHAIN.md). A different toolchain shifts both sizes and hashes — that is the single most important reproduction caveat.

**Where the 12,800 bytes went:** the program's own code is 7,520 bytes in both builds — unchanged. The saving is CRT startup code −7,328, exception tables −992, linker-generated bytes (import table, alignment padding, headers) −4,480. Six-category bills from `tools/pe_attrib.py` are in `docs/bills/`.

**What is NOT verified:** the 13,312-byte build was only observed to stay alive for 2 seconds (~10.7 MB working set) and was then killed. Tray icon, tray menu, global hotkeys, MCI playback, playlist parsing, INI persistence and the single-instance mutex were never tested. With `-nostartfiles` there is no CRT initialization (`__set_app_type`, `_initterm`, `atexit`), so C constructors, stdio init and exception unwinding support are absent. It is a size experiment, not a recipe to ship.

**Entry-point trap:** with `-e,WinMain` nothing fills `nCmdShow` — the fourth parameter of `WinMain` receives whatever was left in the register (a probe recorded `-2063200256`, and `ShowWindow` with it leaves `IsWindowVisible == 0`). MiniPlay drives `ShowWindow` itself and is unaffected; a template copied blindly is not.

**Three costs that cannot be removed:** exception tables cost 1,024 file bytes (`.pdata` 512 + `.xdata` 512, content only 332) and would need a compile-time flag, not a link flag; PE hard overhead is 2,816 bytes (512-byte alignment padding 1,792 + headers 1,024) because 512 is the lowest legal `FileAlignment` — going to 256/128 yields 12,032/11,776 but the loader rejects the image; import table (2,484) and code (6,176) can only shrink by changing the source.

**Negative results** are listed in the Chinese section (11 arms, each with command, byte count and failure mode) and can be re-run with `tools/build-negatives.ps1`. Highlights: `-ffunction-sections` balloons the file to 299,008 B; `-O2` gives 27,648; `--disable-reloc-section` / `--disable-dynamicbase` / `--no-seh` are no-ops on this build; a UCRT-target MinGW lands at 30,208 and cannot be brought back to 26,112.

Cross-language comparison on a shared benchmark: [`docs/LANG-BENCH.md`](docs/LANG-BENCH.md) — those numbers hold only for that benchmark and do not rank languages.

License: MIT.
