/*
 * MiniPlay — 极简本地音频播放器 (Win32 / C)
 * ------------------------------------------------------------------
 * 设计原则：极简、简单、易用。没有主窗口，只有托盘图标 + 全局热键。
 * 解码：系统 winmm 的 mciSendStringW，零第三方解码器、零依赖安装。
 * 播放列表：标准 m3u（一行一个路径，# 开头为注释，支持相对路径）。
 *
 * 热键：Ctrl+Alt+P 播放/暂停   Ctrl+Alt+N 下一首   Ctrl+Alt+B 上一首
 *       Ctrl+Alt+↑ 音量+        Ctrl+Alt+↓ 音量-
 * 托盘：左键单击 = 播放/暂停，右键 = 菜单
 *
 * 构建：gcc -Os -s -mwindows MiniPlay.c -o MiniPlay.exe -lwinmm -lshell32 -lcomdlg32 -luser32 -lgdi32
 */
#define WIN32_LEAN_AND_MEAN
#define _WIN32_WINNT 0x0601
#include <windows.h>
#include <shellapi.h>
#include <commdlg.h>
#include <mmsystem.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>
#include <string.h>

#define MAXTRACKS 512
#define WM_TRAY   (WM_APP + 1)

enum {
    CMD_PLAY = 101, CMD_NEXT, CMD_PREV, CMD_LOAD, CMD_RELOAD, CMD_EXIT,
    CMD_VOLBASE = 200
};

static HINSTANCE g_inst;
static HWND      g_hwnd;
static HICON     g_icon;
static UINT      g_taskbarMsg;
static wchar_t   g_ini[MAX_PATH * 2];
static wchar_t   g_pl[MAX_PATH * 4];
static wchar_t   g_trk[MAXTRACKS][264];
static int       g_n, g_idx = -1;
static int       g_vol = 700;              /* 0..1000 */
static int       g_state;                  /* 0=停 1=播 2=暂停 */
static int       g_failing;                /* 连续打开失败计数，防死循环 */
static int       g_selftest;               /* --selftest 模式，仅用于自动化验收 */
static wchar_t   g_log[MAX_PATH * 2];

/* ---------------------------------------------------------------- MCI */
static int mci(const wchar_t *cmd, wchar_t *out, int cap)
{
    MCIERROR e = mciSendStringW(cmd, out, cap, NULL);
    if (out && cap > 0) out[cap - 1] = 0;
    return e == 0;
}

static void close_track(void)
{
    mci(L"close mp", NULL, 0);
    g_state = 0;
}

static int is_wav(const wchar_t *p)
{
    const wchar_t *e = wcsrchr(p, L'.');
    return e && _wcsicmp(e, L".wav") == 0;
}

/* ------------------------------------------------------- 托盘提示文字 */
static void update_tip(void)
{
    NOTIFYICONDATAW n;
    wchar_t tip[128];
    const wchar_t *base = L"MiniPlay";
    wchar_t tmp[264];

    if (g_idx >= 0 && g_idx < g_n) {
        const wchar_t *p = wcsrchr(g_trk[g_idx], L'\\');
        wcsncpy(tmp, p ? p + 1 : g_trk[g_idx], 263);
        tmp[263] = 0;
        base = tmp;
    }
    _snwprintf(tip, 128, L"%s  %s", g_state == 1 ? L"\u266A" : (g_state == 2 ? L"\u23F8" : L"\u25A0"), base);
    tip[127] = 0;

    ZeroMemory(&n, sizeof n);
    n.cbSize = sizeof n;
    n.hWnd = g_hwnd;
    n.uID = 1;
    n.uFlags = NIF_TIP;
    wcsncpy(n.szTip, tip, 127);
    Shell_NotifyIconW(NIM_MODIFY, &n);
}

static void ballo(const wchar_t *text)
{
    NOTIFYICONDATAW n;
    ZeroMemory(&n, sizeof n);
    n.cbSize = sizeof n;
    n.hWnd = g_hwnd;
    n.uID = 1;
    n.uFlags = NIF_INFO;
    n.dwInfoFlags = NIIF_INFO;
    wcsncpy(n.szInfo, text, 255);
    wcsncpy(n.szInfoTitle, L"MiniPlay", 63);
    Shell_NotifyIconW(NIM_MODIFY, &n);
}

/* 仅 --selftest 模式使用：把每次成功切曲记录到 selftest.log（UTF-8） */
static void selftest_log(int idx, const wchar_t *path)
{
    wchar_t line[1200];
    char utf8[4096];
    HANDLE h;
    DWORD wr = 0;

    if (!g_selftest || !g_log[0]) return;
    _snwprintf(line, 1200, L"%d\t%s\r\n", idx, path);
    if (!WideCharToMultiByte(CP_UTF8, 0, line, -1, utf8, (int)sizeof utf8, NULL, NULL)) return;
    h = CreateFileW(g_log, FILE_APPEND_DATA, FILE_SHARE_READ, NULL, OPEN_ALWAYS, 0, NULL);
    if (h == INVALID_HANDLE_VALUE) return;
    WriteFile(h, utf8, (DWORD)strlen(utf8), &wr, NULL);
    CloseHandle(h);
}

/* ----------------------------------------------------------- 播放控制 */
static int play_idx(int i)
{
    wchar_t cmd[1200];

    if (g_n <= 0) {
        ballo(L"还没有播放列表，右键图标选“打开播放列表(m3u)”。");
        return 0;
    }
    if (i < 0) i = 0;
    if (i >= g_n) i = g_n - 1;

    close_track();
    g_idx = i;

    _snwprintf(cmd, 1200, L"open \"%s\" type %s alias mp",
             g_trk[i], is_wav(g_trk[i]) ? L"waveaudio" : L"mpegvideo");
    if (!mci(cmd, NULL, 0)) {
        _snwprintf(cmd, 1200, L"open \"%s\" alias mp", g_trk[i]);   /* 让 MCI 自己按扩展名挑设备 */
        if (!mci(cmd, NULL, 0)) {
            g_state = 0;
            update_tip();
            if (++g_failing < 3) {                                /* 坏文件自动跳过 */
                return play_idx(i + 1 < g_n ? i + 1 : 0);
            }
            g_failing = 0;
            ballo(L"无法打开这个文件。");
            return 0;
        }
    }
    g_failing = 0;

    _snwprintf(cmd, 1200, L"setaudio mp volume to %d", g_vol);
    mci(cmd, NULL, 0);

    if (!mci(L"play mp", NULL, 0)) {
        g_state = 0;
        update_tip();
        ballo(L"无法播放这个文件。");
        return 0;
    }
    g_state = 1;
    update_tip();
    selftest_log(i, g_trk[i]);
    return 1;
}

static void do_toggle(void)
{
    if (g_state == 1) {
        if (mci(L"pause mp", NULL, 0)) g_state = 2;
    } else if (g_state == 2) {
        if (mci(L"resume mp", NULL, 0)) g_state = 1;
    } else {
        play_idx(g_idx < 0 ? 0 : g_idx);
        return;                                    /* play_idx 自己刷新提示 */
    }
    update_tip();
}

static void do_next(void)
{
    if (g_n <= 0) return;
    play_idx(g_idx + 1 < g_n ? g_idx + 1 : 0);
}

static void do_prev(void)
{
    if (g_n <= 0) return;
    if (g_state == 1) {                             /* 播放中超 3 秒则重头，否则上一首 */
        wchar_t b[64];
        long long pos = 0;
        if (mci(L"status mp position", b, 64)) pos = _wtoi64(b);
        if (pos > 3000) { play_idx(g_idx); return; }
    }
    play_idx(g_idx - 1 >= 0 ? g_idx - 1 : g_n - 1);
}

static void do_vol(int delta)
{
    wchar_t cmd[64];
    g_vol += delta;
    if (g_vol < 0) g_vol = 0;
    if (g_vol > 1000) g_vol = 1000;
    if (g_state) {
        _snwprintf(cmd, 64, L"setaudio mp volume to %d", g_vol);
        mci(cmd, NULL, 0);
    }
}

/* --------------------------------------------------------- 配置持久化 */
static void save_cfg(void)
{
    wchar_t b[32];
    if (g_selftest) return;                 /* 自测模式不落盘，避免污染用户配置 */
    WritePrivateProfileStringW(L"mini", L"playlist", g_pl, g_ini);
    _snwprintf(b, 32, L"%d", g_vol);
    WritePrivateProfileStringW(L"mini", L"volume", b, g_ini);
    _snwprintf(b, 32, L"%d", g_idx < 0 ? 0 : g_idx);
    WritePrivateProfileStringW(L"mini", L"index", b, g_ini);
}

/* ------------------------------------------------------------ m3u 解析 */
static int is_abs_path(const wchar_t *t)
{
    if (((t[0] >= L'A' && t[0] <= L'Z') || (t[0] >= L'a' && t[0] <= L'z')) && t[1] == L':')
        return 1;
    if (t[0] == L'\\' && t[1] == L'\\') return 1;
    return 0;
}

static int file_ok(const wchar_t *p)
{
    DWORD a = GetFileAttributesW(p);
    return a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_DIRECTORY);
}

/* 返回载入的曲目数；path 给 .m3u 时按列表解析，给音频文件时当作单曲 */
static int load_playlist(const wchar_t *path)
{
    HANDLE h;
    DWORD sz = 0, rd = 0;
    char *buf;
    wchar_t *s = NULL, *line, *nl;
    wchar_t base[MAX_PATH * 2];
    int wlen;

    h = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
    if (h == INVALID_HANDLE_VALUE) return 0;
    sz = GetFileSize(h, NULL);
    if (sz == INVALID_FILE_SIZE) { CloseHandle(h); return 0; }

    /* 不是 .m3u/.m3u8 就当单曲：直接把这一条当播放列表 */
    {
        const wchar_t *ext = wcsrchr(path, L'.');
        if (!ext || (_wcsicmp(ext, L".m3u") != 0 && _wcsicmp(ext, L".m3u8") != 0)) {
            CloseHandle(h);
            g_n = 0;
            if (file_ok(path)) {
                wcsncpy(g_trk[0], path, 263);
                g_trk[0][263] = 0;
                g_n = 1;
                wcsncpy(g_pl, path, MAX_PATH * 4 - 1);
                g_pl[MAX_PATH * 4 - 1] = 0;
                g_idx = 0;
                save_cfg();
            }
            return g_n;
        }
    }

    if (sz > (16u << 20)) sz = 16u << 20;
    buf = (char *)malloc(sz + 4);
    if (!buf) { CloseHandle(h); return 0; }
    ReadFile(h, buf, sz, &rd, NULL);
    CloseHandle(h);
    buf[rd] = 0;

    {
        char *q = buf;
        if ((unsigned char)q[0] == 0xEF && (unsigned char)q[1] == 0xBB && (unsigned char)q[2] == 0xBF) q += 3;
        wlen = MultiByteToWideChar(CP_UTF8, 0, q, -1, NULL, 0);
        if (wlen <= 0) { free(buf); return 0; }
        s = (wchar_t *)malloc((size_t)wlen * sizeof(wchar_t) + 2);
        if (!s) { free(buf); return 0; }
        MultiByteToWideChar(CP_UTF8, 0, q, -1, s, wlen);
    }
    free(buf);

    wcsncpy(base, path, MAX_PATH * 2 - 1);
    base[MAX_PATH * 2 - 1] = 0;
    {
        wchar_t *bs = wcsrchr(base, L'\\');
        if (bs) bs[1] = 0; else base[0] = 0;
    }

    g_n = 0;
    line = s;
    while (*line && g_n < MAXTRACKS) {
        int L;
        wchar_t *t;
        nl = wcschr(line, L'\n');
        if (nl) *nl = 0;
        t = line;
        L = (int)wcslen(t);
        while (L > 0 && (t[L - 1] == L'\r' || t[L - 1] == L' ' || t[L - 1] == L'\t')) t[--L] = 0;
        while (*t == L' ' || *t == L'\t') t++;

        if (*t && *t != L'#') {
            if (is_abs_path(t)) {
                wcsncpy(g_trk[g_n], t, 263);
            } else if (base[0]) {
                _snwprintf(g_trk[g_n], 264, L"%s%s", base, t);
            } else {
                wcsncpy(g_trk[g_n], t, 263);
            }
            g_trk[g_n][263] = 0;
            if (file_ok(g_trk[g_n])) g_n++;
        }
        if (!nl) break;
        line = nl + 1;
    }
    free(s);

    wcsncpy(g_pl, path, MAX_PATH * 4 - 1);
    g_pl[MAX_PATH * 4 - 1] = 0;
    if (g_n > 0) { g_idx = 0; save_cfg(); }
    return g_n;
}

/* --------------------------------------------------------------- 图标 */
static HICON make_icon(void)
{
    const int S = 16;
    BITMAPINFO bi;
    HBITMAP color, mask;
    void *bits = NULL;
    ICONINFO ii;
    int x, y;

    ZeroMemory(&bi, sizeof bi);
    bi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    bi.bmiHeader.biWidth = S;
    bi.bmiHeader.biHeight = -S;
    bi.bmiHeader.biPlanes = 1;
    bi.bmiHeader.biBitCount = 32;
    bi.bmiHeader.biCompression = BI_RGB;

    color = CreateDIBSection(NULL, &bi, DIB_RGB_COLORS, &bits, NULL, 0);
    if (!color || !bits) return LoadIconW(NULL, MAKEINTRESOURCEW(32512));

    {
        unsigned char *px = (unsigned char *)bits;
        const float ax = 5.2f, ay = 3.6f, bx = 12.2f, by = 8.0f, cx = 5.2f, cy = 12.4f;
        for (y = 0; y < S; y++) {
            for (x = 0; x < S; x++) {
                int sc = 0, st = 0, k;
                for (k = 0; k < 4; k++) {
                    float sx = (float)x + 0.25f + 0.5f * (k & 1);
                    float sy = (float)y + 0.25f + 0.5f * (k >> 1);
                    float dx = sx - 7.5f, dy = sy - 7.5f;
                    if (dx * dx + dy * dy <= 7.3f * 7.3f) sc++;
                    {
                        float d1 = (bx - ax) * (sy - ay) - (by - ay) * (sx - ax);
                        float d2 = (cx - bx) * (sy - by) - (cy - by) * (sx - bx);
                        float d3 = (ax - cx) * (sy - cy) - (ay - cy) * (sx - cx);
                        if (d1 >= 0 && d2 >= 0 && d3 >= 0) st++;
                        if (d1 <= 0 && d2 <= 0 && d3 <= 0) st++;
                    }
                }
                px[(y * S + x) * 4 + 0] = 235;   /* B */
                px[(y * S + x) * 4 + 1] = 110;   /* G */
                px[(y * S + x) * 4 + 2] = 45;    /* R */
                px[(y * S + x) * 4 + 3] = (unsigned char)(sc * 255 / 4);
                if (st) {
                    px[(y * S + x) * 4 + 0] = 255;
                    px[(y * S + x) * 4 + 1] = 255;
                    px[(y * S + x) * 4 + 2] = 255;
                    px[(y * S + x) * 4 + 3] = (unsigned char)(st * 255 / 4);
                }
            }
        }
    }

    mask = CreateBitmap(S, S, 1, 1, NULL);
    ZeroMemory(&ii, sizeof ii);
    ii.fIcon = TRUE;
    ii.hbmColor = color;
    ii.hbmMask = mask;
    {
        HICON ic = CreateIconIndirect(&ii);
        DeleteObject(mask);
        DeleteObject(color);
        if (ic) return ic;
    }
    return LoadIconW(NULL, MAKEINTRESOURCEW(32512));
}

/* ------------------------------------------------------------- 托盘/菜单 */
static void tray_add(void)
{
    NOTIFYICONDATAW n;
    ZeroMemory(&n, sizeof n);
    n.cbSize = sizeof n;
    n.hWnd = g_hwnd;
    n.uID = 1;
    n.uFlags = NIF_ICON | NIF_MESSAGE;
    n.uCallbackMessage = WM_TRAY;
    n.hIcon = g_icon;
    Shell_NotifyIconW(NIM_ADD, &n);
    update_tip();
}

static void tray_del(void)
{
    NOTIFYICONDATAW n;
    ZeroMemory(&n, sizeof n);
    n.cbSize = sizeof n;
    n.hWnd = g_hwnd;
    n.uID = 1;
    Shell_NotifyIconW(NIM_DELETE, &n);
}

static void show_menu(void)
{
    HMENU m = CreatePopupMenu();
    HMENU v;
    POINT pt;
    int i;
    static const int lv[] = {0, 250, 500, 700, 900, 1000};
    wchar_t lbl[32];

    if (!m) return;
    AppendMenuW(m, MF_STRING, CMD_PLAY, g_state == 1 ? L"暂停\tCtrl+Alt+P" : L"播放\tCtrl+Alt+P");
    AppendMenuW(m, MF_STRING, CMD_PREV, L"上一首\tCtrl+Alt+B");
    AppendMenuW(m, MF_STRING, CMD_NEXT, L"下一首\tCtrl+Alt+N");
    AppendMenuW(m, MF_SEPARATOR, 0, NULL);

    v = CreatePopupMenu();
    for (i = 0; i < 6; i++) {
        _snwprintf(lbl, 32, L"%d%%", lv[i] / 10);
        AppendMenuW(v, MF_STRING | (g_vol == lv[i] ? MF_CHECKED : 0), CMD_VOLBASE + i, lbl);
    }
    AppendMenuW(m, MF_POPUP, (UINT_PTR)v, L"音量\tCtrl+Alt+\u2191\u2193");
    AppendMenuW(m, MF_SEPARATOR, 0, NULL);
    AppendMenuW(m, MF_STRING, CMD_LOAD, L"打开播放列表…");
    AppendMenuW(m, MF_STRING, CMD_RELOAD, L"重新载入");
    AppendMenuW(m, MF_SEPARATOR, 0, NULL);
    AppendMenuW(m, MF_STRING, CMD_EXIT, L"退出");

    GetCursorPos(&pt);
    SetForegroundWindow(g_hwnd);
    TrackPopupMenu(m, TPM_RIGHTBUTTON, pt.x, pt.y, 0, g_hwnd, NULL);
    PostMessage(g_hwnd, WM_NULL, 0, 0);
    DestroyMenu(m);
}

static void do_open(void)
{
    OPENFILENAMEW o;
    wchar_t f[MAX_PATH * 4] = L"";
    HMODULE lib;
    BOOL (WINAPI *pGetOpenFileNameW)(LPOPENFILENAMEW);   /* 按需加载 comdlg32，不常驻 */

    ZeroMemory(&o, sizeof o);
    o.lStructSize = sizeof o;
    o.hwndOwner = g_hwnd;
    o.lpstrFilter = L"播放列表 (*.m3u;*.m3u8)\0*.m3u;*.m3u8\0音频文件\0*.mp3;*.wav;*.wma;*.m4a;*.aac\0所有文件\0*.*\0";
    o.lpstrFile = f;
    o.nMaxFile = MAX_PATH * 4;
    o.Flags = OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR;
    o.lpstrTitle = L"打开播放列表或音频文件";

    lib = LoadLibraryW(L"comdlg32.dll");
    pGetOpenFileNameW = lib ? (BOOL (WINAPI *)(LPOPENFILENAMEW))GetProcAddress(lib, "GetOpenFileNameW") : NULL;
    if (!pGetOpenFileNameW) {
        if (lib) FreeLibrary(lib);
        ballo(L"系统缺少 comdlg32，无法弹选择框。");
        return;
    }
    SetForegroundWindow(g_hwnd);
    if (pGetOpenFileNameW(&o)) {
        if (load_playlist(f)) {
            play_idx(0);
            save_cfg();
        } else {
            ballo(L"列表里没有找到可播放的文件。");
        }
    }
    FreeLibrary(lib);
}

/* ------------------------------------------------------------- 窗口过程 */
static LRESULT CALLBACK wp(HWND h, UINT msg, WPARAM w, LPARAM l)
{
    switch (msg) {
    case WM_TRAY:
        switch (LOWORD(l)) {
        case WM_LBUTTONUP:
        case WM_LBUTTONDBLCLK:
            do_toggle();
            return 0;
        case WM_RBUTTONUP:
        case WM_CONTEXTMENU:
            show_menu();
            return 0;
        }
        return 0;

    case WM_HOTKEY:
        switch (w) {
        case 1: do_toggle(); break;
        case 2: do_next();   break;
        case 3: do_prev();   break;
        case 4: do_vol(+50); break;
        case 5: do_vol(-50); break;
        }
        return 0;

    case WM_COMMAND:
        if (w == CMD_PLAY) do_toggle();
        else if (w == CMD_NEXT) do_next();
        else if (w == CMD_PREV) do_prev();
        else if (w == CMD_LOAD) do_open();
        else if (w == CMD_RELOAD) {
            if (g_pl[0]) {
                int keep = g_idx;
                if (load_playlist(g_pl) && keep >= 0 && keep < g_n) play_idx(keep);
            }
        } else if (w == CMD_EXIT) {
            DestroyWindow(h);
        } else if (w >= CMD_VOLBASE && w < CMD_VOLBASE + 6) {
            static const int lv[] = {0, 250, 500, 700, 900, 1000};
            g_vol = lv[w - CMD_VOLBASE];
            if (g_state) {
                wchar_t c[64];
                _snwprintf(c, 64, L"setaudio mp volume to %d", g_vol);
                mci(c, NULL, 0);
            }
            save_cfg();
        }
        return 0;

    case WM_TIMER:
        if (w == 2) { DestroyWindow(h); return 0; }   /* --selftest 到时自退 */
        if (g_state == 1) {
            wchar_t b[64];
            if (mci(L"status mp mode", b, 64) && _wcsicmp(b, L"stopped") == 0) {
                if (g_idx + 1 < g_n) play_idx(g_idx + 1);
                else { g_state = 0; update_tip(); }
            }
        }
        return 0;

    case WM_DESTROY:
        KillTimer(h, 1);
        close_track();
        save_cfg();
        tray_del();
        PostQuitMessage(0);
        return 0;
    }

    if (msg == g_taskbarMsg) {                 /* explorer 重启后重挂托盘 */
        tray_add();
        return 0;
    }
    return DefWindowProcW(h, msg, w, l);
}

/* ----------------------------------------------------------------- 入口 */
int WINAPI WinMain(HINSTANCE inst, HINSTANCE prev, LPSTR cmdline, int show)
{
    WNDCLASSEXW wc;
    MSG m;
    HANDLE once;
    wchar_t exe[MAX_PATH * 2];
    int argc = 0, i;
    LPWSTR *argv;

    (void)prev; (void)cmdline; (void)show;
    g_inst = inst;

    once = CreateMutexW(NULL, TRUE, L"MiniPlay.SingleInstance");
    if (once && GetLastError() == ERROR_ALREADY_EXISTS) return 0;

    GetModuleFileNameW(NULL, exe, MAX_PATH * 2);
    wcsncpy(g_ini, exe, MAX_PATH * 2 - 1);
    {
        wchar_t *p = wcsrchr(g_ini, L'.');
        if (p) wcscpy(p, L".ini");
    }
    wcsncpy(g_log, exe, MAX_PATH * 2 - 1);
    {
        wchar_t *p = wcsrchr(g_log, L'.');
        if (p) wcscpy(p, L"_selftest.log");
    }

    ZeroMemory(&wc, sizeof wc);
    wc.cbSize = sizeof wc;
    wc.lpfnWndProc = wp;
    wc.hInstance = inst;
    wc.lpszClassName = L"MiniPlayWnd";
    if (!RegisterClassExW(&wc)) return 1;

    g_hwnd = CreateWindowExW(0, L"MiniPlayWnd", L"MiniPlay", WS_POPUP,
                             0, 0, 0, 0, NULL, NULL, inst, NULL);
    if (!g_hwnd) return 1;

    g_icon = make_icon();
    g_taskbarMsg = RegisterWindowMessageW(L"TaskbarCreated");

    GetPrivateProfileStringW(L"mini", L"playlist", L"", g_pl, MAX_PATH * 4, g_ini);
    g_vol = GetPrivateProfileIntW(L"mini", L"volume", 700, g_ini);
    if (g_vol < 0) g_vol = 0;
    if (g_vol > 1000) g_vol = 1000;

    if (g_pl[0]) {
        int idx = GetPrivateProfileIntW(L"mini", L"index", 0, g_ini);
        if (load_playlist(g_pl)) g_idx = (idx >= 0 && idx < g_n) ? idx : 0;
    }

    argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (argv && argc > 1) {
        int a = 1;
        if (_wcsicmp(argv[a], L"--selftest") == 0) { g_selftest = 1; a++; }
        if (a < argc && load_playlist(argv[a])) play_idx(0);
    }
    if (argv) LocalFree(argv);

    tray_add();

    RegisterHotKey(NULL, 1, MOD_CONTROL | MOD_ALT, 'P');
    RegisterHotKey(NULL, 2, MOD_CONTROL | MOD_ALT, 'N');
    RegisterHotKey(NULL, 3, MOD_CONTROL | MOD_ALT, 'B');
    RegisterHotKey(NULL, 4, MOD_CONTROL | MOD_ALT, VK_UP);
    RegisterHotKey(NULL, 5, MOD_CONTROL | MOD_ALT, VK_DOWN);

    if (g_n == 0) ballo(L"右键托盘图标 → 打开播放列表(m3u)。Ctrl+Alt+P 播放/暂停。");

    SetTimer(g_hwnd, 1, 300, NULL);
    if (g_selftest) SetTimer(g_hwnd, 2, 12000, NULL);

    while (GetMessageW(&m, NULL, 0, 0) > 0) {
        TranslateMessage(&m);
        DispatchMessageW(&m);
    }

    for (i = 1; i <= 5; i++) UnregisterHotKey(NULL, i);
    if (once) { ReleaseMutex(once); CloseHandle(once); }
    return 0;
}
