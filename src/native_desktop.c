#include "native_runtime.h"

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <windowsx.h>
#include <process.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

enum {
    DESK_OPEN = 1, DESK_POLL, DESK_HOST_STATE, DESK_CAPTURE, DESK_READ,
    DESK_BEGIN_IMAGE, DESK_WRITE, DESK_PRESENT, DESK_INPUT, DESK_CLOSE,
    DESK_PERMISSION, DESK_FRAME_TIMING, DESK_APPEND_CAPTURE, DESK_WRITE_BUFFER, DESK_WAIT
};
enum { HOST = 1, VIEWER };
enum { MOVE = 1, DOWN, UP, TEXT, KEY, ALLOW = 10, STOP };
enum { ID_WINDOWS = 1, ID_REFRESH, ID_ALLOW, ID_STOP, ID_ALLOW_INPUT, ID_PAUSE, ID_WINDOW_FILTER };
enum { MAX_WIDTH = 640, MAX_HEIGHT = 360, MAX_FRAME = MAX_WIDTH * MAX_HEIGHT * 4 };
enum { VIEW_HEADER = 78, VIEW_FOOTER = 35, VIEW_PADDING = 15 };

typedef struct {
    int kind, x, y;
} DeskEvent;

typedef struct {
    unsigned char *data;
    int width, height, filled;
} DeskImage;

typedef struct {
    HWND target;
    unsigned generation;
    HANDLE worker;
    DeskImage image;
} DeskCapture;

static HWND window, label, allow_button, windows_list, window_filter, input_check, pause_button, stop_button;
static HWND target, clicked;
static DWORD target_process;
static int mode, host_state, mouse_down, input_allowed, input_paused;
static unsigned verified_frames, unchanged_frames, frame_time;
static unsigned capture_generation;
static DeskCapture *capture_job;
static DeskImage picture, receiving;
static DeskEvent events[128];
static unsigned first_event, event_count;
static const wchar_t CLASS_NAME[] = L"YAttendedDesktop";
static HFONT display_font, normal_font, details_font;
static HBRUSH background_brush;

#define DESK_BG RGB(12, 20, 35)
#define DESK_PANEL RGB(20, 32, 52)
#define DESK_WELL RGB(5, 12, 23)
#define DESK_TEXT RGB(236, 243, 253)
#define DESK_MUTED RGB(153, 177, 207)
#define DESK_LINE RGB(49, 69, 99)
#define DESK_ACCENT RGB(54, 117, 226)
#define DESK_GREEN RGB(79, 216, 161)

static void clear_image(DeskImage *image) {
    free(image->data);
    *image = (DeskImage){0};
}

static int image_bytes(const DeskImage *image) {
    return image->width * image->height * 4;
}

static void push_event(int kind, int x, int y) {
    if (kind == MOVE && event_count) {
        DeskEvent *last = &events[(first_event + event_count - 1) % 128];
        if (last->kind == MOVE) {
            last->x = x;
            last->y = y;
            return;
        }
    }
    if (event_count == 128) {
        first_event = (first_event + 1) % 128;
        --event_count;
    }
    events[(first_event + event_count++) % 128] = (DeskEvent){kind, x, y};
}

static int own_target_is_available(void) {
    DWORD current = 0;
    if (!target || !IsWindowVisible(target) || IsIconic(target) || IsHungAppWindow(target)) return 0;
    GetWindowThreadProcessId(target, &current);
    return current && current == target_process;
}

static void host_banner(const wchar_t *message) {
    SetWindowTextW(label, message);
    EnableWindow(allow_button, host_state == 1 && own_target_is_available());
    EnableWindow(windows_list, host_state != 2);
    EnableWindow(window_filter, host_state != 2);
    EnableWindow(input_check, host_state != 2);
    EnableWindow(GetDlgItem(window, ID_REFRESH), host_state != 2);
    InvalidateRect(window, NULL, FALSE);
}

static int title_matches(const wchar_t *title, const wchar_t *query) {
    int length = (int)wcslen(query);
    int last = (int)wcslen(title) - length;
    if (!length) return 1;
    for (int start = 0; start <= last; ++start) {
        if (CompareStringOrdinal(title + start, length, query, length, TRUE) == CSTR_EQUAL) return 1;
    }
    return 0;
}

static BOOL CALLBACK add_window(HWND candidate, LPARAM query) {
    DWORD owner = 0;
    GetWindowThreadProcessId(candidate, &owner);
    if (!owner || owner == GetCurrentProcessId() || !IsWindowVisible(candidate)
        || IsIconic(candidate) || IsHungAppWindow(candidate) || GetWindow(candidate, GW_OWNER)
        || candidate == GetDesktopWindow() || candidate == GetShellWindow()
        || GetWindowLongPtrW(candidate, GWL_EXSTYLE) & WS_EX_TOOLWINDOW) return TRUE;
    wchar_t title[160] = {0};
    if (!GetWindowTextW(candidate, title, 160) || !title_matches(title, (const wchar_t *)query)) return TRUE;
    wchar_t type[64];
    if (GetClassNameW(candidate, type, 64) && !wcscmp(type, CLASS_NAME)) return TRUE;
    LRESULT index = SendMessageW(windows_list, CB_ADDSTRING, 0, (LPARAM)title);
    if (index >= 0) SendMessageW(windows_list, CB_SETITEMDATA, index, (LPARAM)candidate);
    return TRUE;
}

static void host_select_window(void) {
    if (host_state == 2) return;
    LRESULT index = SendMessageW(windows_list, CB_GETCURSEL, 0, 0);
    if (index == CB_ERR) return;
    LRESULT item = SendMessageW(windows_list, CB_GETITEMDATA, index, 0);
    if (item == CB_ERR) return;
    target = (HWND)item;
    GetWindowThreadProcessId(target, &target_process);
    clicked = NULL;
    host_banner(host_state == 1 ? L"连接请求已验证。确认选定窗口后，可以允许加入。"
                                : L"已选窗口。客户端请求连接时将在这里显示。");
}

static void host_refresh_windows(void) {
    if (host_state == 2 || !windows_list || !window_filter) return;
    target = NULL;
    clicked = NULL;
    wchar_t query[160] = {0};
    GetWindowTextW(window_filter, query, 160);
    SendMessageW(windows_list, CB_RESETCONTENT, 0, 0);
    EnumWindows(add_window, (LPARAM)query);
    LRESULT count = SendMessageW(windows_list, CB_GETCOUNT, 0, 0);
    if (query[0] && count == 1) {
        SendMessageW(windows_list, CB_SETCURSEL, 0, 0);
        host_select_window();
    } else {
        host_banner(count > 0 ? L"从列表选择这次要共享的窗口。" : L"没有匹配的窗口。");
    }
}

static RECT picture_rect(void) {
    RECT client = {0};
    GetClientRect(window, &client);
    if (!picture.width || !picture.height) return (RECT){0, 0, 0, 0};
    int width = client.right - 2 * VIEW_PADDING;
    int available_height = client.bottom - VIEW_HEADER - VIEW_FOOTER - 2 * VIEW_PADDING;
    if (width < 1 || available_height < 1) return (RECT){0, 0, 0, 0};
    int height = width * picture.height / picture.width;
    if (height > available_height) {
        height = available_height;
        width = height * picture.width / picture.height;
    }
    int x = (client.right - width) / 2;
    int y = VIEW_HEADER + VIEW_PADDING + (available_height - height) / 2;
    return (RECT){x, y, x + width, y + height};
}

static void viewer_pointer(int kind, LPARAM position) {
    RECT rect = picture_rect();
    int x = GET_X_LPARAM(position);
    int y = GET_Y_LPARAM(position);
    if (!input_allowed || input_paused || rect.right <= rect.left || rect.bottom <= rect.top) return;
    if (kind == DOWN && (x < rect.left || x >= rect.right || y < rect.top || y >= rect.bottom)) return;
    if (kind == MOVE && !mouse_down) return;
    if (kind == UP && !mouse_down) return;
    if (x < rect.left) x = rect.left;
    if (y < rect.top) y = rect.top;
    if (x >= rect.right) x = rect.right - 1;
    if (y >= rect.bottom) y = rect.bottom - 1;
    push_event(kind, (x - rect.left) * 65535 / (rect.right - rect.left),
               (y - rect.top) * 65535 / (rect.bottom - rect.top));
    if (kind == DOWN) {
        mouse_down = 1;
        SetCapture(window);
        SetFocus(window);
    } else if (kind == UP) {
        mouse_down = 0;
        ReleaseCapture();
    }
}

static int navigation_key(int key) {
    return key == VK_DELETE || key == VK_HOME || key == VK_END
        || (key >= VK_LEFT && key <= VK_DOWN);
}

static void fill(HDC dc, RECT rect, COLORREF color) {
    HBRUSH brush = CreateSolidBrush(color);
    if (!brush) return;
    FillRect(dc, &rect, brush);
    DeleteObject(brush);
}

static void draw_text(HDC dc, RECT bounds, const wchar_t *text, HFONT font, COLORREF color, UINT align) {
    HFONT previous = SelectObject(dc, font);
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, color);
    DrawTextW(dc, text, -1, &bounds, align | DT_SINGLELINE | DT_VCENTER | DT_END_ELLIPSIS | DT_NOPREFIX);
    if (previous) SelectObject(dc, previous);
}

static void paint_control(const DRAWITEMSTRUCT *item) {
    COLORREF background = DESK_PANEL;
    COLORREF foreground = DESK_TEXT;
    wchar_t caption[64];
    GetWindowTextW(item->hwndItem, caption, 64);
    if (item->CtlID == ID_ALLOW) background = DESK_ACCENT;
    if (item->CtlID == ID_STOP) background = RGB(107, 39, 58);
    if (item->itemState & ODS_SELECTED) background = RGB(63, 83, 112);
    if (item->itemState & ODS_DISABLED) {
        background = DESK_WELL;
        foreground = DESK_MUTED;
    }
    fill(item->hDC, item->rcItem, background);
    draw_text(item->hDC, item->rcItem, caption, normal_font, foreground, DT_CENTER);
    if (item->itemState & ODS_FOCUS) {
        RECT inner = item->rcItem;
        InflateRect(&inner, -3, -3);
        DrawFocusRect(item->hDC, &inner);
    }
}

static void paint_desktop(HWND handle) {
    PAINTSTRUCT paint;
    HDC dc = BeginPaint(handle, &paint);
    RECT bounds;
    GetClientRect(handle, &bounds);
    fill(dc, bounds, DESK_BG);
    fill(dc, (RECT){0, 0, bounds.right, VIEW_HEADER}, DESK_PANEL);
    fill(dc, (RECT){0, VIEW_HEADER - 1, bounds.right, VIEW_HEADER}, DESK_LINE);
    draw_text(dc, (RECT){22, 10, bounds.right - 270, 46}, L"Y 远程桌面", display_font, DESK_TEXT, DT_LEFT);
    if (mode == HOST) {
        const wchar_t *state = host_state == 2 ? L"正在共享" : host_state == 1 ? L"待授权" : L"等待连接";
        draw_text(dc, (RECT){22, 45, bounds.right - 22, 65}, state, details_font,
                  host_state == 2 ? DESK_GREEN : DESK_MUTED, DT_LEFT);
    } else {
        const wchar_t *state = picture.data ? (input_allowed ? L"正在接收 · 对方允许键鼠" : L"正在接收 · 仅查看")
                                             : L"已授权 · 正在接收第一帧";
        draw_text(dc, (RECT){22, 45, bounds.right - 220, 65}, state, details_font,
                  picture.data ? DESK_GREEN : DESK_MUTED, DT_LEFT);
        RECT well = {VIEW_PADDING, VIEW_HEADER + 10, bounds.right - VIEW_PADDING,
                     bounds.bottom - VIEW_FOOTER - 9};
        fill(dc, well, DESK_WELL);
        if (picture.data) {
            RECT rect = picture_rect();
            BITMAPINFO bitmap = {0};
            bitmap.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
            bitmap.bmiHeader.biWidth = picture.width;
            bitmap.bmiHeader.biHeight = -picture.height;
            bitmap.bmiHeader.biPlanes = 1;
            bitmap.bmiHeader.biBitCount = 32;
            StretchDIBits(dc, rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top,
                          0, 0, picture.width, picture.height, picture.data, &bitmap,
                          DIB_RGB_COLORS, SRCCOPY);
        } else {
            draw_text(dc, well, L"正在等待共享窗口的画面", normal_font, DESK_MUTED, DT_CENTER);
        }
        wchar_t metrics[180];
        swprintf(metrics, 180, L"%d × %d    ·    已校验 %u 帧    ·    静止跳过 %u 帧    ·    最近取帧 %u ms",
                 picture.width, picture.height, verified_frames, unchanged_frames, frame_time);
        draw_text(dc, (RECT){22, bounds.bottom - VIEW_FOOTER, bounds.right - 22, bounds.bottom - 2},
                  metrics, details_font, DESK_MUTED, DT_LEFT);
    }
    EndPaint(handle, &paint);
}

static LRESULT CALLBACK desktop_window(HWND handle, UINT message, WPARAM wparam, LPARAM lparam) {
    if (message == WM_CLOSE) {
        DestroyWindow(handle);
        return 0;
    }
    if (message == WM_DESTROY) {
        window = NULL;
        return 0;
    }
    if (message == WM_PAINT) {
        paint_desktop(handle);
        return 0;
    }
    if (message == WM_ERASEBKGND) return 1;
    if (message == WM_DRAWITEM) {
        paint_control((const DRAWITEMSTRUCT *)lparam);
        return TRUE;
    }
    if (message == WM_CTLCOLORSTATIC || message == WM_CTLCOLORBTN) {
        HDC dc = (HDC)wparam;
        SetTextColor(dc, DESK_MUTED);
        SetBkColor(dc, DESK_BG);
        return (LRESULT)background_brush;
    }
    if (mode == HOST && message == WM_COMMAND) {
        switch (LOWORD(wparam)) {
        case ID_WINDOWS:
            if (HIWORD(wparam) == CBN_SELCHANGE) host_select_window();
            return 0;
        case ID_WINDOW_FILTER:
            if (HIWORD(wparam) == EN_CHANGE) host_refresh_windows();
            return 0;
        case ID_REFRESH:
            host_refresh_windows();
            return 0;
        case ID_ALLOW:
            if (host_state == 1 && own_target_is_available()) push_event(ALLOW, 0, 0);
            return 0;
        case ID_STOP:
            push_event(STOP, 0, 0);
            return 0;
        }
    }
    if (mode == VIEWER) {
        switch (message) {
        case WM_GETMINMAXINFO: {
            MINMAXINFO *limits = (MINMAXINFO *)lparam;
            limits->ptMinTrackSize.x = 620;
            limits->ptMinTrackSize.y = 390;
            return 0;
        }
        case WM_SIZE:
            if (pause_button) MoveWindow(pause_button, LOWORD(lparam) - 222, 24, 105, 33, TRUE);
            if (stop_button) MoveWindow(stop_button, LOWORD(lparam) - 106, 24, 86, 33, TRUE);
            InvalidateRect(handle, NULL, FALSE);
            return 0;
        case WM_COMMAND:
            if (LOWORD(wparam) == ID_STOP) {
                DestroyWindow(handle);
                return 0;
            }
            if (LOWORD(wparam) == ID_PAUSE && input_allowed) {
                input_paused = !input_paused;
                SetWindowTextW(pause_button, input_paused ? L"恢复键鼠" : L"暂停键鼠");
                if (!input_paused) SetFocus(handle);
                return 0;
            }
            break;
        case WM_LBUTTONDOWN: viewer_pointer(DOWN, lparam); return 0;
        case WM_LBUTTONUP: viewer_pointer(UP, lparam); return 0;
        case WM_MOUSEMOVE: viewer_pointer(MOVE, lparam); return 0;
        case WM_CHAR:
            if (input_allowed && !input_paused && picture.data) push_event(TEXT, (int)wparam, 0);
            return 0;
        case WM_KEYDOWN:
            if (input_allowed && !input_paused && picture.data && navigation_key((int)wparam))
                push_event(KEY, (int)wparam, 0);
            return 0;
        }
    }
    return DefWindowProcW(handle, message, wparam, lparam);
}

static HWND make_button(HINSTANCE module, int id, const wchar_t *title, int x, int y, int width) {
    HWND control = CreateWindowW(L"BUTTON", title, WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_OWNERDRAW,
                                 x, y, width, 33, window, (HMENU)(intptr_t)id, module, NULL);
    if (control) SendMessageW(control, WM_SETFONT, (WPARAM)normal_font, TRUE);
    return control;
}

static int desktop_open(int64_t requested_mode) {
    if (window || (requested_mode != HOST && requested_mode != VIEWER)) return -1;
    mode = (int)requested_mode;
    host_state = 0;
    mouse_down = 0;
    input_allowed = input_paused = 0;
    verified_frames = unchanged_frames = frame_time = 0;
    label = allow_button = windows_list = window_filter = input_check = pause_button = stop_button = NULL;
    first_event = event_count = 0;
    HINSTANCE module = GetModuleHandleW(NULL);
    display_font = CreateFontW(-26, 0, 0, 0, FW_SEMIBOLD, 0, 0, 0, DEFAULT_CHARSET, 0, 0,
                               CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Microsoft YaHei UI");
    normal_font = CreateFontW(-16, 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET, 0, 0,
                              CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Microsoft YaHei UI");
    details_font = CreateFontW(-14, 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET, 0, 0,
                               CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Microsoft YaHei UI");
    background_brush = CreateSolidBrush(DESK_BG);
    if (!display_font || !normal_font || !details_font || !background_brush) return -1;
    WNDCLASSW type = {0};
    type.lpfnWndProc = desktop_window;
    type.hInstance = module;
    type.hCursor = LoadCursorW(NULL, MAKEINTRESOURCEW(32512));
    type.hbrBackground = (HBRUSH)(COLOR_WINDOW + 1);
    type.lpszClassName = CLASS_NAME;
    if (!RegisterClassW(&type) && GetLastError() != ERROR_CLASS_ALREADY_EXISTS) return -1;
    window = CreateWindowExW(mode == HOST ? WS_EX_TOPMOST : 0, CLASS_NAME,
                             mode == HOST ? L"Y 桌面协助 · 被控端" : L"Y 桌面协助 · 控制端",
                             mode == HOST ? WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU : WS_OVERLAPPEDWINDOW,
                             CW_USEDEFAULT, CW_USEDEFAULT, mode == HOST ? 620 : 1040, mode == HOST ? 350 : 650,
                             NULL, NULL, module, NULL);
    if (!window) return -1;
    if (mode == HOST) {
        label = CreateWindowW(L"STATIC", L"请选择要共享的窗口。", WS_CHILD | WS_VISIBLE,
                              22, 101, 568, 30, window, NULL, module, NULL);
        HWND filter_label = CreateWindowW(L"STATIC", L"筛选窗口标题", WS_CHILD | WS_VISIBLE,
                                         22, 141, 120, 26, window, NULL, module, NULL);
        window_filter = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"", WS_CHILD | WS_VISIBLE |
                                         WS_TABSTOP | ES_AUTOHSCROLL,
                                         150, 136, 435, 33, window, (HMENU)(intptr_t)ID_WINDOW_FILTER, module, NULL);
        windows_list = CreateWindowW(L"COMBOBOX", L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP |
                                     CBS_DROPDOWNLIST | WS_VSCROLL,
                                     22, 178, 424, 250, window, (HMENU)(intptr_t)ID_WINDOWS, module, NULL);
        input_check = CreateWindowW(L"BUTTON", L"允许键盘和鼠标操作", WS_CHILD | WS_VISIBLE | WS_TABSTOP |
                                     BS_AUTOCHECKBOX, 22, 225, 280, 27, window,
                                     (HMENU)(intptr_t)ID_ALLOW_INPUT, module, NULL);
        HWND refresh = make_button(module, ID_REFRESH, L"刷新窗口", 459, 175, 126);
        allow_button = make_button(module, ID_ALLOW, L"允许会话", 321, 260, 124);
        stop_button = make_button(module, ID_STOP, L"断开", 459, 260, 126);
        if (!label || !filter_label || !window_filter || !windows_list || !input_check ||
            !refresh || !allow_button || !stop_button) {
            DestroyWindow(window);
            return -1;
        }
        HWND controls[] = {label, filter_label, window_filter, windows_list, input_check};
        for (size_t i = 0; i < sizeof controls / sizeof *controls; ++i)
            SendMessageW(controls[i], WM_SETFONT, (WPARAM)normal_font, TRUE);
        SendMessageW(windows_list, CB_SETITEMHEIGHT, (WPARAM)-1, 29);
        SendMessageW(window_filter, EM_LIMITTEXT, 159, 0);
        host_refresh_windows();
    } else {
        RECT bounds;
        GetClientRect(window, &bounds);
        pause_button = make_button(module, ID_PAUSE, L"暂停键鼠", bounds.right - 222, 24, 105);
        stop_button = make_button(module, ID_STOP, L"断开", bounds.right - 106, 24, 86);
        if (!pause_button || !stop_button) {
            DestroyWindow(window);
            return -1;
        }
        EnableWindow(pause_button, FALSE);
    }
    ShowWindow(window, SW_SHOW);
    return 0;
}

static int poll_event(int64_t *output) {
    MSG message;
    for (int i = 0; i < 64 && PeekMessageW(&message, NULL, 0, 0, PM_REMOVE); ++i) {
        TranslateMessage(&message);
        DispatchMessageW(&message);
    }
    if (!window) return -2;
    if (mode == HOST && host_state == 2 && !own_target_is_available()) return STOP;
    if (!event_count) return 0;
    DeskEvent event = events[first_event];
    first_event = (first_event + 1) % 128;
    --event_count;
    output[0] = event.kind;
    output[1] = event.x;
    output[2] = event.y;
    return event.kind;
}

static int wait_for_event(int64_t milliseconds, int64_t *output) {
    if (milliseconds < 0 || milliseconds > INT32_MAX) return -1;
    if (window && !event_count && milliseconds > 0) {
        DWORD result = MsgWaitForMultipleObjectsEx(0, NULL, (DWORD)milliseconds, QS_ALLINPUT, MWMO_INPUTAVAILABLE);
        if (result == WAIT_FAILED) return -1;
    }
    return poll_event(output);
}

static int set_host_state(int64_t state) {
    if (mode != HOST || !window || state < 0 || state > 2) return -1;
    if (state == 2 && (host_state != 1 || !own_target_is_available())) return -1;
    int previous = host_state;
    host_state = (int)state;
    if (previous != state) ++capture_generation;
    first_event = event_count = 0;
    clicked = NULL;
    if (state == 0) {
        input_allowed = 0;
        if (previous != 0) {
            SendMessageW(input_check, BM_SETCHECK, BST_UNCHECKED, 0);
            host_refresh_windows();
            host_banner(L"会话已结束。选择窗口后可以发起下一次会话。");
        } else {
            host_banner(L"待连接。每次会话须在此窗口允许。");
        }
    }
    if (state == 1) host_banner(L"有已验证的连接请求。选择窗口后，请确认会话。");
    if (state == 2) {
        input_allowed = SendMessageW(input_check, BM_GETCHECK, 0, 0) == BST_CHECKED;
        host_banner(input_allowed ? L"正在共享窗口 · 允许键鼠。断开后立即停止。"
                                   : L"正在共享窗口 · 仅查看。断开后立即停止。");
    }
    return 0;
}

static void capture_bitmap(HWND source_window, DeskImage *image) {
    RECT bounds;
    if (!GetClientRect(source_window, &bounds)) return;
    int width = bounds.right, height = bounds.bottom;
    if (width <= 0 || height <= 0 || width > 3840 || height > 2160) return;
    int scaled_width = width, scaled_height = height;
    if (scaled_width > MAX_WIDTH) {
        scaled_height = scaled_height * MAX_WIDTH / scaled_width;
        scaled_width = MAX_WIDTH;
    }
    if (scaled_height > MAX_HEIGHT) {
        scaled_width = scaled_width * MAX_HEIGHT / scaled_height;
        scaled_height = MAX_HEIGHT;
    }
    if (scaled_width < 1 || scaled_height < 1) return;

    HDC source = GetDC(source_window);
    HDC capture = source ? CreateCompatibleDC(source) : NULL;
    HDC scaled = source ? CreateCompatibleDC(source) : NULL;
    HBITMAP full = source ? CreateCompatibleBitmap(source, width, height) : NULL;
    BITMAPINFO bitmap = {0};
    bitmap.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    bitmap.bmiHeader.biWidth = scaled_width;
    bitmap.bmiHeader.biHeight = -scaled_height;
    bitmap.bmiHeader.biPlanes = 1;
    bitmap.bmiHeader.biBitCount = 32;
    void *pixels = NULL;
    HBITMAP small = scaled ? CreateDIBSection(scaled, &bitmap, DIB_RGB_COLORS, &pixels, NULL, 0) : NULL;
    if (capture && scaled && full && small && pixels) {
        HGDIOBJ previous_capture = SelectObject(capture, full);
        HGDIOBJ previous_scaled = SelectObject(scaled, small);
        PatBlt(capture, 0, 0, width, height, BLACKNESS);
        SetStretchBltMode(scaled, COLORONCOLOR);
        const UINT render_full_content = 2;
        if ((PrintWindow(source_window, capture, PW_CLIENTONLY | render_full_content)
             || PrintWindow(source_window, capture, PW_CLIENTONLY))
            && StretchBlt(scaled, 0, 0, scaled_width, scaled_height, capture, 0, 0, width, height, SRCCOPY)) {
            GdiFlush();
            int bytes = scaled_width * scaled_height * 4;
            unsigned char *data = malloc(bytes);
            if (data) {
                memcpy(data, pixels, bytes);
                for (int offset = 3; offset < bytes; offset += 4) data[offset] = 0;
                *image = (DeskImage){data, scaled_width, scaled_height, bytes};
            }
        }
        SelectObject(capture, previous_capture);
        SelectObject(scaled, previous_scaled);
    }
    if (small) DeleteObject(small);
    if (full) DeleteObject(full);
    if (scaled) DeleteDC(scaled);
    if (capture) DeleteDC(capture);
    if (source) ReleaseDC(source_window, source);
}

static unsigned __stdcall capture_worker(void *argument) {
    DeskCapture *job = argument;
    capture_bitmap(job->target, &job->image);
    return 0;
}

static void discard_completed_capture(void) {
    if (!capture_job || WaitForSingleObject(capture_job->worker, 0) != WAIT_OBJECT_0) return;
    CloseHandle(capture_job->worker);
    clear_image(&capture_job->image);
    free(capture_job);
    capture_job = NULL;
}

static int capture_window(int64_t *metadata) {
    if (mode != HOST || host_state != 2 || !own_target_is_available()) return -1;
    // PrintWindow may wait on another process. Keep local approval and disconnect responsive.
    if (capture_job && capture_job->generation != capture_generation) discard_completed_capture();
    if (!capture_job) {
        capture_job = calloc(1, sizeof *capture_job);
        if (!capture_job) return -1;
        capture_job->target = target;
        capture_job->generation = capture_generation;
        capture_job->worker = (HANDLE)_beginthreadex(NULL, 0, capture_worker, capture_job, 0, NULL);
        if (!capture_job->worker) {
            free(capture_job);
            capture_job = NULL;
            return -1;
        }
    }
    if (WaitForSingleObject(capture_job->worker, 90) != WAIT_OBJECT_0) return -1;
    int result = -1;
    DeskImage *image = &capture_job->image;
    if (image->data && capture_job->generation == capture_generation && own_target_is_available()) {
        if (picture.data && picture.width == image->width && picture.height == image->height
            && !memcmp(picture.data, image->data, image_bytes(image))) {
            result = 1;
        } else {
            DeskImage previous = picture;
            picture = *image;
            *image = previous;
            result = 0;
        }
        metadata[0] = picture.width;
        metadata[1] = picture.height;
        metadata[2] = image_bytes(&picture);
    }
    discard_completed_capture();
    return result;
}

static int deliver_input(int64_t *input) {
    if (mode != HOST || host_state != 2 || !input_allowed || !own_target_is_available()) return -1;
    int64_t kind = input[0], a = input[1], b = input[2];
    if (kind == TEXT || kind == KEY) {
        HWND receiver = clicked && IsChild(target, clicked) ? clicked : target;
        if (kind == TEXT && (a == L'\r' || a == L'\t' || a == L'\b'
                             || (a >= 32 && a <= 65535 && a != 127)))
            return PostMessageW(receiver, WM_CHAR, (WPARAM)a, 1) ? 0 : -1;
        if (kind == KEY && a >= 0 && a <= 255 && navigation_key((int)a)) {
            PostMessageW(receiver, WM_KEYDOWN, (WPARAM)a, 1);
            return PostMessageW(receiver, WM_KEYUP, (WPARAM)a, 1) ? 0 : -1;
        }
        return -1;
    }
    if (kind < MOVE || kind > UP || a < 0 || a > 65535 || b < 0 || b > 65535) return -1;
    RECT bounds;
    if (!GetClientRect(target, &bounds) || bounds.right < 1 || bounds.bottom < 1) return -1;
    POINT point = {(LONG)(a * (bounds.right - 1) / 65535), (LONG)(b * (bounds.bottom - 1) / 65535)};
    HWND receiver = target;
    if (kind == DOWN) {
        for (int depth = 0; depth < 8; ++depth) {
            HWND child = ChildWindowFromPointEx(receiver, point, CWP_SKIPINVISIBLE | CWP_SKIPDISABLED);
            if (!child || child == receiver || !IsChild(target, child)) break;
            MapWindowPoints(receiver, child, &point, 1);
            receiver = child;
        }
        clicked = receiver;
    } else if (clicked && IsChild(target, clicked)) {
        receiver = clicked;
        MapWindowPoints(target, receiver, &point, 1);
    }
    UINT message = kind == DOWN ? WM_LBUTTONDOWN : kind == UP ? WM_LBUTTONUP : WM_MOUSEMOVE;
    return PostMessageW(receiver, message, kind == UP ? 0 : MK_LBUTTON,
                        MAKELPARAM(point.x, point.y)) ? 0 : -1;
}

int64_t y_desktop_call(int64_t *memory) {
    int64_t frame = memory[Y_EBP];
    if (frame < 0 || frame > Y_MEMORY_SIZE - 4) return -1;
    const int64_t *args = memory + frame;
    int64_t operation = args[0], offset = args[1], base = args[2], count = args[3];
    if (operation == DESK_APPEND_CAPTURE) {
        if (mode != HOST || host_state != 2 || !picture.data || !own_target_is_available() ||
            count < 0 || count > image_bytes(&picture) || offset < 0 || offset > image_bytes(&picture) - count)
            return -1;
        unsigned char *output = y_buffer_append_span(base, count);
        if (!output) return -1;
        memcpy(output, picture.data + offset, (size_t)count);
        y_buffer_commit_append(base, count);
        return count;
    }
    if (operation == DESK_WRITE_BUFFER) {
        if (mode != VIEWER || !receiving.data || offset != receiving.filled ||
            count < 0 || count > image_bytes(&receiving) - offset) return -1;
        const unsigned char *input = y_buffer_read_span(base, 0, count);
        if (!input) return -1;
        memcpy(receiving.data + offset, input, (size_t)count);
        receiving.filled += (int)count;
        return count;
    }
    if (count < 0 || count > 2048 || base < 0 || base > Y_MEMORY_SIZE - count) return -1;
    int64_t *data = memory + base;
    if (operation == DESK_OPEN) return desktop_open(offset);
    if (operation == DESK_POLL && count == 3) return poll_event(data);
    if (operation == DESK_WAIT && count == 3) return wait_for_event(offset, data);
    if (operation == DESK_HOST_STATE) return set_host_state(offset);
    if (operation == DESK_PERMISSION && mode == HOST) return input_allowed;
    if (operation == DESK_PERMISSION && mode == VIEWER && (offset == 0 || offset == 1)) {
        input_allowed = (int)offset;
        EnableWindow(pause_button, input_allowed);
        return 0;
    }
    if (operation == DESK_FRAME_TIMING && mode == VIEWER && count == 1 && offset >= 0 && offset <= 30000) {
        frame_time = (unsigned)offset;
        if (data[0]) ++unchanged_frames;
        InvalidateRect(window, NULL, FALSE);
        return 0;
    }
    if (operation == DESK_CAPTURE && count == 3) return capture_window(data);
    if (operation == DESK_INPUT && count == 3) return deliver_input(data);
    if (operation == DESK_READ && mode == HOST && host_state == 2) {
        if (offset < 0 || offset > image_bytes(&picture) - count) return -1;
        for (int64_t i = 0; i < count; ++i) data[i] = picture.data[offset + i];
        return count;
    }
    if (operation == DESK_BEGIN_IMAGE && count == 3 && mode == VIEWER) {
        if (data[0] < 1 || data[0] > MAX_WIDTH || data[1] < 1 || data[1] > MAX_HEIGHT
            || data[2] != data[0] * data[1] * 4) return -1;
        unsigned char *block = realloc(receiving.data, (size_t)data[2]);
        if (!block) return -1;
        receiving = (DeskImage){block, (int)data[0], (int)data[1], 0};
        return 0;
    }
    if (operation == DESK_WRITE && mode == VIEWER) {
        if (!receiving.data || offset != receiving.filled || count > image_bytes(&receiving) - offset) return -1;
        for (int64_t i = 0; i < count; ++i) {
            if (data[i] < 0 || data[i] > 255) return -1;
            receiving.data[offset + i] = (unsigned char)data[i];
        }
        receiving.filled += (int)count;
        return count;
    }
    if (operation == DESK_PRESENT && mode == VIEWER && window) {
        if (!receiving.data || receiving.filled != image_bytes(&receiving)) return -1;
        DeskImage previous = picture;
        picture = receiving;
        receiving = previous;
        ++verified_frames;
        InvalidateRect(window, NULL, FALSE);
        return 0;
    }
    if (operation == DESK_CLOSE) {
        if (window) DestroyWindow(window);
        clear_image(&picture);
        clear_image(&receiving);
        discard_completed_capture();
        if (display_font) DeleteObject(display_font);
        if (normal_font) DeleteObject(normal_font);
        if (details_font) DeleteObject(details_font);
        if (background_brush) DeleteObject(background_brush);
        display_font = normal_font = details_font = NULL;
        background_brush = NULL;
        mode = 0;
        host_state = 0;
        target = clicked = NULL;
        return 0;
    }
    return -1;
}

#else
int64_t y_desktop_call(int64_t *memory) {
    (void)memory;
    return -1;
}
#endif
