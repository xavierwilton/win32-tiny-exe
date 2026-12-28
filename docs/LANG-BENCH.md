# 最小 Win32 GUI EXE 体积实测

基准为同一台 Windows x64 机器上的 BENCH Win32 程序族：窗口标题和类名均为 `BENCH`，题面口径为 300×200 窗口、300 ms 定时器自退。

部分早期源码实际按 320×200 构建；下表保留各次构建的原始字节数，未把宽度差异改写成重测值。

| 语言 | 工具链与版本 | 关键编译/链接参数 | 字节数 | SHA256 | 一句话备注 |
|---|---|---|---:|---|---|
| C | w64devkit gcc 16.2.0 | `gcc -Os -s -Wl,--no-insert-timestamp -mwindows -nostartfiles -Wl,-e,WinMain -Wl,--gc-sections` | 3584 | `95FF5B630A926E36A62CE8C56BBC66A9E511C9318C4CDE41804D9B4865717E4B` | 仅导入 `user32.dll`；记录为约 18 ms 出窗、309–329 ms 自退、退出码 0。 |
| C | w64devkit gcc 16.2.0；关闭异常表的对照构建 | 沿用基础构建的主要参数；原始账单注明关闭 `.pdata`/`.xdata` 异常表，未列出完整追加开关。 | 2560 | `187D5B3F593EEE73F6808A7B13B15118C747E1B3BC7C636ABCFF6D6CAFC5D7F3` | 比基础版少两个 512 B 异常节；`user32.dll` 导入仍为 9 个函数。 |
| TinyCC | TinyCC 0.9.27 | `tcc -mwindows -nostdlib -L<toolchain>/lib -luser32 bench.c winstart.c` | 2560 | `A083774EA79DE4FEC6FBE95764675482B3C4A49887F37A0CEDF1362B2C8FF840` | `-O1` 与 `-O2` 均为 2560 B；自写 `_winstart`；`dllchar=0x0`。 |
| Odin | Odin dev-2026-12a | `odin build bench.odin -file -o:size -no-crt -no-thread-local -subsystem:windows -no-entry-point -out:bench_odin.exe` | 6144 | `5E26F3EE469929CD8E422BBD8E716D8C62CA528A04E4D0571506A8B651207C34` | 自写 `MainCrtStartup`；另导入 `KERNEL32.dll` 的 `RtlMoveMemory`、`RtlFillMemory`。 |
| D | LDC 1.43.0 betterC | `ldc2 -betterC -Oz -L/NODEFAULTLIB -L/SUBSYSTEM:WINDOWS -L/ENTRY:WinMain -L/OPT:REF -L/OPT:ICF` | 3584 | `B228DDA035F1836E406E41734CFAF550C00EE0DD307902F2031A369846FDADAC` | 类名需为 `__gshared`；记录为约 18 ms 出窗、323 ms 自退、退出码 0。 |
| Rust | `rustc 1.101.0 (4fe83d837 2026-12-22)`；GNU 目标；gcc 16.2.0 | `rustc --target x86_64-pc-windows-gnu -C opt-level=z -C panic=abort -C lto=fat -C strip=symbols -C codegen-units=1 -C linker=<toolchain>/bin/gcc -C link-arg=-nostartfiles -C link-arg=-Wl,-e,WinMain -C link-arg=-Wl,--gc-sections -C link-arg=-Wl,--no-insert-timestamp -C link-arg=-mwindows -C link-arg=-Wl,--disable-reloc-section` | 3584 | `D8FBBAB51F819A217C96C14F37D813CC1083A2FFA3E0CEBF07F02E7CE4EFA68E` | 无 CRT 导入；Win32 枚举到 `BENCH`，约 325 ms 退出、退出码 0。 |
| Rust 可见性修正臂 | 同上，GNU 目标 | 与 GNU 成功构建相同，源码改为固定 `ShowWindow(hwnd,1)`。 | 3584 | `6F9E9B12A379B3855377F66E4795FD3D00FA25A3DFF609AC5C584E44F0367BEC` | 窗口可见，但自动运行中未按 300 ms 路径自退；C 的同改动对照也复现该现象。 |
| Rust | `rustc 1.101.0 (4fe83d837 2026-12-22)`；MSVC 目标；MSVC BuildTools 14.44.35207 | `rustc --target x86_64-pc-windows-msvc -C opt-level=z -C panic=abort -C lto=fat -C strip=symbols -C codegen-units=1 -C link-arg=/ENTRY:WinMain -C link-arg=/SUBSYSTEM:WINDOWS -C link-arg=/NODEFAULTLIB -C link-arg=/OPT:REF,ICF -C link-arg=/ALIGN:512` | 3072 | `F7239672F5B468891C0B59FB7F7625B5C38206070418EA59498BE30E3D98E12E` | 无独立 `.xdata` 节；约 328 ms 退出、退出码 0；链接器有 `LNK4108` 警告。 |
| Rust 可见性修正臂 | 同上，MSVC 目标 | 与 MSVC 成功构建相同，源码改为固定 `ShowWindow(hwnd,1)`。 | 3072 | `FAE5A038290DD53CCA52742F24A477368D8F160DD1C5323A7845684DE677A34E` | 窗口可见，但自动运行中未按原定时器路径自退。 |
| Rust std GUI | `rustc 1.101.0 (4fe83d837 2026-12-22)`；MSVC 目标 | `rustc -C opt-level=3 -C link-arg=/SUBSYSTEM:WINDOWS bench_std.rs` | 115200 | `AB2BC5F223622F06A2AC2B24301CEC11C0CA3C76532707C1DF27BB7C468D1F87` | 记录为 8–16 ms 出现并可见、316 ms 退出、退出码 0；带完整 CRT/系统运行时导入。 |
| Rust std CUI 对照 | `rustc 1.101.0 (4fe83d837 2026-12-22)`；MSVC 目标 | `rustc -C opt-level=3 bench_std.rs` | 123392 | `14BA098B1E6F55097292D5419374F2B4A6885EEA524163321BA268FC3050CB5A` | 默认 CUI 子系统，并有 `LNK4031` 警告；不是 GUI 子系统产物。 |
| Zig GNU 默认/剥离 | Zig 0.17.1；`x86_64-windows-gnu` | `zig build-exe bench.zig -O ReleaseSmall --subsystem windows -fentry=WinMain -target x86_64-windows-gnu`；另测 `-fstrip --gc-sections`。 | 3072 | `034950019D9E593B0DF2A3BB4CF0E6E0F78EE8A778D933E48B6CC7A70DB23FC8` | 两种参数记录均为 3072 B；含 512 B `.buildid` raw 数据。 |
| Zig GNU 最小裁剪 | Zig 0.17.1；`x86_64-windows-gnu` | `-fstrip --gc-sections -fno-unwind-tables -fno-stack-check`；另测 `-fno-dll-export-fns` 与 `--build-id=none`。 | 2560 | `119C56F6B3C5B3F77DEEAB7B4C939067DD5C71C7C0E233100B9DAD396CA40ADF` | `--build-id=none` 未删除 `.buildid`；仅导入 `USER32.dll`。 |
| Zig MSVC 默认 | Zig 0.17.1；`x86_64-windows-msvc` | `zig build-exe bench.zig -O ReleaseSmall --subsystem windows -fentry=WinMain -target x86_64-windows-msvc` | 2560 | `898BDC3256EE0FB93F94F5E8B477922806EEE0977739BF6F9EFC08A331482B98` | 保留 `.pdata`；无独立 `.xdata`，导入表并入 `.rdata`。 |
| Zig MSVC 最小裁剪 | Zig 0.17.1；`x86_64-windows-msvc` | `-fstrip --gc-sections -fno-unwind-tables -fno-stack-check -fno-dll-export-fns` | 2048 | `E171E83C52624187BA28CD606F7041EAF23EB04996D0787FFCF23E31CD7D6971` | 无 `.pdata`/`.xdata`，仅导入 `USER32.dll`；记录约 0.33 s 自退、退出码 0。 |
| Zig 带 CRT 对照 | Zig 0.17.1；`x86_64-windows-gnu` | `-fstrip --gc-sections -fno-dll-export-fns -lc`；叠加 `-fno-unwind-tables` 时链接失败，因此未加该开关。 | 66560 | `C7DC40D19FE2868BE0200259BC1FC709B1C23EAFB3F13270EBD06E12223C64F3` | 8 个 DLL、49 个导入函数；复测标题可见、约 344 ms 自退、退出码 0。 |
| Zig 固定显示参数臂 | Zig 0.17.1；`x86_64-windows-gnu` | 源码为 `bench_vis.zig`，固定 `SW_SHOWNORMAL=1`；其余使用 GNU 最小裁剪参数。 | 2560 | `9C0C9FAC87F410FC1958568835AC46B4A41FDAB16EE352372855939D8ED6C35E` | 非等价修改；记录为窗口可枚举但未按 300 ms 路径退出，部分轮次还出现无窗口存活现象。 |
| Go 默认产物 | Go `go1.27.5` | 构建命令与链接参数未记录；源码使用 `syscall` 懒加载 `user32.dll`，窗口宽为 320。 | 1316864 | `34F269CAD2F9A1391B20254539F70683435022F0E01FC751F94389BD2D306307` | 字节数取现存 `go_bench.exe` 文件长度；未找到成文运行验收记录。 |
| Go 裁剪产物 | Go `go1.27.5` | 具体裁剪参数未记录；产物名为 `go_bench_trim.exe`，源码与默认产物同属一个 BENCH 程序。 | 1301504 | `61A6E328429026E74ED99F443FF7A515E334F659941B8788C4DDE05405336AD4` | 字节数取现存 EXE 文件长度；未找到成文运行验收记录。 |
| C# P/Invoke 版 | 编译器版本与构建命令未记录 | 构建参数未记录；源码为 `bench_pinvoke.cs`，直接声明并调用 Win32 函数，窗口宽为 320。 | 5632 | `9D64DE536E0D3E701681BC513CDD3A9047D0FFAB07C9274814FC16F55AD33437` | 字节数取现存 `cs_pinvoke.exe` 文件长度；无成文工具链、参数或运行验收记录。 |
| C# WinForms 版 | 编译器版本与构建命令未记录 | 构建参数未记录；源码为 `bench_winforms.cs`，使用 `System.Windows.Forms`，窗口宽为 320。 | 4096 | `0E72C847DD9CC42AC6D65308B9A172FF1CF301F0BA713BF569D9391B1B034B65` | 字节数取现存 `cs_winforms.exe` 文件长度；无成文工具链、参数或运行验收记录。 |

C、TinyCC、Odin、D 的 SHA256 为原始记录值；其余 SHA256 为汇总时对素材目录内现存 EXE 计算的值。

## 未产出 EXE 的工具链

| 语言/版本 | 尝试参数 | 卡点 | 字节数 | SHA256 |
|---|---|---|---:|---|
| C3 v0.8.7 | `c3c compile bench.c3 --target windows-x64 --reloc=none -Os --win-subsystem=windows --wincrt=none --link-libc=no --use-stdlib=no --no-entry`，另试不同 linker、`--print-linking` 与 `-z` 传参。 | 默认配置拉入 `std.*`、`compiler_rt`、`libc` 目标，并报 `undefined WinMain / _fltused / _tls_index`；`--use-stdlib=no` 后在前端解析失败，入口属性与导出可见性未打通。 | 未实测 | — |
| Nim 2.4.4 | 常规 GUI 构建：`nim c --opt:size --app:gui --mm:arc --passL:-luser32 --out:bench_nim_std.exe`；无 CRT 尝试另加函数节、`--gc-sections`、`-nostartfiles`、自定义入口和 TLS 桩参数。 | 实测代码生成约 30,057 行 C；最后停在手写 Win32 原型与 Nim 强制包含的 `windows.h` 类型不兼容，且无 CRT 入口、TLS 与 Nim 运行时符号未完成链接。 | 未实测 | — |

## 排序结论

按原始字节升序，已产出 EXE 的记录为：2048 B（Zig MSVC 最小裁剪）小于 2560 B（TinyCC、C 关闭异常表、Zig GNU 多组构建、Zig MSVC 默认构建），小于 3072 B（Zig GNU 默认/剥离、Rust MSVC），小于 3584 B（C、D、Rust GNU 及其固定显示参数臂），小于 4096 B（C# WinForms）与 5632 B（C# P/Invoke），小于 6144 B（Odin）、66560 B（Zig 带 CRT 对照）、115200 B（Rust std GUI）、123392 B（Rust std CUI 对照）、1301504 B（Go 裁剪产物）和 1316864 B（Go 默认产物）。C3、Nim 未产出 EXE，不参与排序。C#、Go 缺少同口径的成文编译参数与运行验收，Rust std 与 Zig CRT 产物带完整运行时，固定显示参数臂是非等价修改；因此该顺序只是本次文件大小顺序，不是同口径无 CRT 最小运行时路线的最终排名。

> 脚注：这些数只对这份基准成立，不代表语言优劣；不同工具链版本会改字节数。
