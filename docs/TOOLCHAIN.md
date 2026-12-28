# 工具链记录（复现成败的关键）

体积与哈希都是**工具链决定的**，不是源码决定的。换一个 GCC 构建、换 binutils、换 CRT 目标，字节数与 SHA256 立刻变。所以这一页把实测环境写死；`build.ps1` 每次运行也会把同样的信息打印在日志开头。

## 产出这三个数的工具链（必须用这个）

| 项 | 值 |
|---|---|
| 发行版 | w64devkit **2.12.1**（便携包，解压即用） |
| 编译器 | `gcc version 16.2.0 (GCC)` |
| 目标三元组 | `x86_64-w64-mingw32`（`gcc -dumpmachine` 原样输出） |
| CRT 目标 | **msvcrt.dll**（不是 UCRT —— 见下文，这条会改变 4 KB） |
| 线程模型 | `posix`（`--enable-threads=posix`，本次源码不涉及线程） |
| binutils | `GNU ld (GNU Binutils) 2.47.20260726` |
| windres | `GNU windres (GNU Binutils) 2.47.20260726` |
| 宿主 | Windows x64，PowerShell 7.6.4 |
| 字节账单 | Python 3.14.4（`tools/pe_attrib.py`，纯标准库） |

`gcc -v` 原文（仅隐去本机路径）：

```
Using built-in specs.
Target: x86_64-w64-mingw32
Configured with: /dl/gcc/configure --prefix=/w64devkit --with-sysroot=/w64devkit --with-native-system-header-dir=/include --with-arch-32=pentium4 --with-fpmath=sse --enable-multilib --target=x86_64-w64-mingw32 --host=x86_64-w64-mingw32 --enable-static --disable-shared --with-pic --with-gmp=/deps --with-mpc=/deps --with-mpfr=/deps --enable-languages=c,c++,fortran --enable-libgomp --enable-threads=posix --enable-tls --enable-version-specific-runtime-libs --disable-libstdcxx-verbose --disable-dependency-tracking --disable-lto --disable-nls --disable-win32-registry --enable-mingw-wildcard 'CXX_FOR_TARGET=x86_64-w64-mingw32-c++ -nostdinc++' CFLAGS_FOR_TARGET=-O2 CXXFLAGS_FOR_TARGET=-O2 LDFLAGS_FOR_TARGET=-s CFLAGS=-O2 CXXFLAGS=-O2 LDFLAGS='-s '
Thread model: posix
Supported LTO compression algorithms: zlib
gcc version 16.2.0 (GCC)
```

w64devkit 包内 `VERSION.txt` 内容为 `2.12.1`。

## 为什么强调 msvcrt

同一份源码换成 UCRT 目标的 MinGW（WinLibs `x86_64-w64-mingw32-ucrt-posix-seh`，同为 GCC 16.2.0、同为 binutils 2.47.20260726），普通 CRT 构建是 **31,232 B**，加 `--gc-sections` 是 **30,208 B**，比 26,112 多 **4,096 B**，而且追不平：

- `.idata` 从 4,096 涨到 5,120：多了 9 个 `api-ms-win-crt-*` 桩 DLL（导入 DLL 从 6 个变 14 个）；
- `.rsrc` 多出 1,024：链接器自动塞入 688 字节的默认 manifest（longPathAware / asInvoker）；
- `.eh_frame` 多出 512：一个只占 4 字节内容的空段，纯对齐开销。

## 两个会改哈希的参数（必须保留）

| 参数 | 作用 |
|---|---|
| `-Wl,--no-insert-timestamp` | 把 PE 头的 COFF 时间戳写成 0。不加则每次构建哈希都不同，字节数不变。 |
| `-s` | strip 掉符号表与调试信息。不加则文件多出约 5 万字节（同一配方未 strip 构建实测 76,450 B），哈希完全不同。 |

如果去掉这两个中的任一个，`build.ps1` 会报 DIFF；那是预期行为，不要去改脚本里记录的期望值。
