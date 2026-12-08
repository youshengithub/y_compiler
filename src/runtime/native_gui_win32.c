#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0602
#endif
#define WIN32_LEAN_AND_MEAN
#define COBJMACROS
#include <windows.h>
#include <commctrl.h>
#include <commdlg.h>
#include <wincodec.h>

#include "native_runtime.h"

#include <limits.h>
#include <stdlib.h>
#include <wchar.h>

enum {
    WINDOW, LABEL, BUTTON, ENTRY, CHECKBOX, LIST, PROGRESS, PANEL, IMAGE,
    EVENT_CAPACITY = 256, WINDOW_MARGIN = 12, CONTROL_GAP = 6,
    PREVIEW_WIDTH = 320, PREVIEW_HEIGHT = 200,
};

typedef struct GuiWindow {
    int64_t events[EVENT_CAPACITY];
    unsigned head, count;
    wchar_t *last_directory;
} GuiWindow;

typedef struct GuiControl {
    int64_t handle;
    int kind, direction;
    int width, height, fill_width, fill_height;
    int64_t event, activation;
    HWND hwnd;
    HBITMAP image;
    GuiWindow *state;
    struct GuiControl *root, *parent, *child, *sibling, *next;
} GuiControl;

static GuiControl *controls;
static int64_t next_handle;
static HFONT font;
static int initialized;
static int com_initialized;
static const wchar_t window_class[] = L"YNativeWidgetWindow";

static int minimum(int a, int b) { return a < b ? a : b; }
static int maximum(int a, int b) { return a > b ? a : b; }

void y_gui_init(const char *executable, const char *script) {
    (void)executable;
    (void)script;
}

static GuiControl *find_control(int64_t handle) {
    for (GuiControl *control = controls; control; control = control->next) {
        if (control->handle == handle) return control;
    }
    return NULL;
}

static GuiControl *find_window_control(HWND hwnd) {
    for (GuiControl *control = controls; control; control = control->next) {
        if (control->hwnd == hwnd) return control;
    }
    return NULL;
}

static void remember(GuiControl *control) {
    control->next = controls;
    controls = control;
    if (control->parent) {
        GuiControl **last = &control->parent->child;
        while (*last) last = &(*last)->sibling;
        *last = control;
    }
}

static void forget(GuiControl *control) {
    if (control->parent) {
        GuiControl **link = &control->parent->child;
        while (*link != control) link = &(*link)->sibling;
        *link = control->sibling;
    }
    GuiControl **entry = &controls;
    while (*entry != control) entry = &(*entry)->next;
    *entry = control->next;
}

static void destroy_control(GuiControl *control) {
    while (control->child) destroy_control(control->child);
    if (control->hwnd) DestroyWindow(control->hwnd);
    if (control->image) DeleteObject(control->image);
    if (control->state) {
        free(control->state->last_directory);
        free(control->state);
    }
    forget(control);
    free(control);
}

static void cleanup(void) {
    while (controls) destroy_control(controls->root);
    if (font) DeleteObject(font);
    if (com_initialized) CoUninitialize();
}

static void queue_event(GuiControl *control, int64_t event) {
    GuiWindow *window = control->root->state;
    if (event <= 0 || window->count == EVENT_CAPACITY) return;
    window->events[(window->head + window->count) % EVENT_CAPACITY] = event;
    ++window->count;
}

static int text_width(GuiControl *control) {
    wchar_t contents[256];
    HDC dc = GetDC(control->hwnd);
    if (!dc) return 80;
    HGDIOBJ saved = SelectObject(dc, font);
    SIZE bounds = {0};
    int length = GetWindowTextW(control->hwnd, contents, (int)(sizeof contents / sizeof *contents));
    GetTextExtentPoint32W(dc, contents, length, &bounds);
    if (saved) SelectObject(dc, saved);
    ReleaseDC(control->hwnd, dc);
    return minimum(bounds.cx, 360);
}

static int is_container(const GuiControl *control) {
    return control->kind == WINDOW || control->kind == PANEL;
}

static int horizontal(const GuiControl *control) {
    return control->kind == PANEL && (control->direction & 1);
}

static void measure(GuiControl *control) {
    control->fill_width = control->fill_height = 0;
    switch (control->kind) {
    case WINDOW:
    case PANEL: {
        int width = 0, height = 0, gap = 0;
        int row = horizontal(control);
        for (GuiControl *child = control->child; child; child = child->sibling) {
            measure(child);
            width = row ? minimum(4096, width + gap + child->width) : maximum(width, child->width);
            height = row ? maximum(height, child->height) : minimum(4096, height + gap + child->height);
            control->fill_width |= child->fill_width;
            control->fill_height |= child->fill_height;
            gap = CONTROL_GAP;
        }
        control->width = width;
        control->height = height;
        break;
    }
    case LABEL:
        control->width = maximum(30, text_width(control) + 8);
        control->height = 24;
        break;
    case BUTTON:
    case CHECKBOX:
        control->width = maximum(72, text_width(control) + 28);
        control->height = 29;
        break;
    case ENTRY:
        control->width = 96;
        control->height = 29;
        control->fill_width = 1;
        break;
    case LIST:
        control->width = 248;
        control->height = 140;
        control->fill_width = control->fill_height = 1;
        break;
    case PROGRESS:
        control->width = 130;
        control->height = 17;
        control->fill_width = 1;
        break;
    case IMAGE:
        control->width = 256;
        control->height = 150;
        control->fill_width = control->fill_height = 1;
        break;
    }
}

static void layout(GuiControl *control, int x, int y, int width, int height) {
    if (!is_container(control)) {
        MoveWindow(control->hwnd, x, y, maximum(1, width), maximum(1, height), TRUE);
        return;
    }
    int row = horizontal(control);
    int64_t wanted = 0;
    int flexible = 0, gap = 0;
    for (GuiControl *child = control->child; child; child = child->sibling) {
        wanted += (row ? child->width : child->height) + gap;
        flexible += row ? child->fill_width : child->fill_height;
        gap = CONTROL_GAP;
    }
    int available = row ? width : height;
    int spare = wanted < available ? available - (int)wanted : 0;
    for (GuiControl *child = control->child; child; child = child->sibling) {
        int grows = row ? child->fill_width : child->fill_height;
        int size = row ? child->width : child->height;
        if (wanted > available) size = maximum(1, (int)((int64_t)size * available / wanted));
        if (grows && flexible) {
            int extra = spare / flexible--;
            spare -= extra;
            size += extra;
        }
        int cross = row ? height : width;
        int cross_fill = row ? child->fill_height : child->fill_width;
        if (!cross_fill) cross = minimum(cross, row ? child->height : child->width);
        if (row) {
            layout(child, x, y, size, cross);
            x += size + CONTROL_GAP;
        } else {
            layout(child, x, y, cross, size);
            y += size + CONTROL_GAP;
        }
    }
}

static void resize_window(GuiControl *window) {
    RECT bounds;
    if (!window->hwnd || !GetClientRect(window->hwnd, &bounds)) return;
    measure(window);
    layout(window, WINDOW_MARGIN, WINDOW_MARGIN,
           maximum(0, bounds.right - 2 * WINDOW_MARGIN),
           maximum(0, bounds.bottom - 2 * WINDOW_MARGIN));
}

static LRESULT CALLBACK control_keys(HWND hwnd, UINT message, WPARAM key, LPARAM args,
                                     UINT_PTR subclass, DWORD_PTR context) {
    GuiControl *control = (GuiControl *)context;
    if (message == WM_LBUTTONDBLCLK && control->kind == LIST) {
        LRESULT hit = SendMessageW(hwnd, LB_ITEMFROMPOINT, 0, args);
        RECT row;
        int y = (short)HIWORD(args);
        if (HIWORD(hit) || SendMessageW(hwnd, LB_GETITEMRECT, LOWORD(hit), (LPARAM)&row) == LB_ERR ||
            y < row.top || y >= row.bottom) return 0;
    }
    if (message == WM_KEYDOWN && key == VK_RETURN) {
        if (control->kind == ENTRY && control->event) {
            queue_event(control, control->event);
            return 0;
        }
        if (control->kind == LIST && control->activation) {
            if (SendMessageW(hwnd, LB_GETCURSEL, 0, 0) != LB_ERR) queue_event(control, control->activation);
            return 0;
        }
    }
    if (message == WM_CHAR && key == L'\r' &&
        ((control->kind == ENTRY && control->event) || (control->kind == LIST && control->activation)))
        return 0;
    if (message == WM_NCDESTROY) RemoveWindowSubclass(hwnd, control_keys, subclass);
    return DefSubclassProc(hwnd, message, key, args);
}

static void paint_image(GuiControl *control, const DRAWITEMSTRUCT *item) {
    FillRect(item->hDC, &item->rcItem, GetSysColorBrush(COLOR_3DFACE));
    BITMAP image;
    if (!control->image || !GetObjectW(control->image, sizeof image, &image)) return;
    int width = item->rcItem.right - item->rcItem.left;
    int height = item->rcItem.bottom - item->rcItem.top;
    int draw_width = minimum(width, image.bmWidth), draw_height = minimum(height, image.bmHeight);
    if (draw_width * image.bmHeight < draw_height * image.bmWidth)
        draw_height = draw_width * image.bmHeight / image.bmWidth;
    else
        draw_width = draw_height * image.bmWidth / image.bmHeight;
    if (draw_width < 1 || draw_height < 1) return;
    HDC source = CreateCompatibleDC(item->hDC);
    if (!source) return;
    HGDIOBJ saved = SelectObject(source, control->image);
    if (saved) {
        StretchBlt(item->hDC, item->rcItem.left + (width - draw_width) / 2,
                   item->rcItem.top + (height - draw_height) / 2, draw_width, draw_height,
                   source, 0, 0, image.bmWidth, image.bmHeight, SRCCOPY);
        SelectObject(source, saved);
    }
    DeleteDC(source);
}

static LRESULT CALLBACK window_proc(HWND hwnd, UINT message, WPARAM details, LPARAM value) {
    if (message == WM_NCCREATE) {
        const CREATESTRUCTW *creation = (const CREATESTRUCTW *)value;
        SetWindowLongPtrW(hwnd, GWLP_USERDATA, (LONG_PTR)creation->lpCreateParams);
    }
    GuiControl *window = (GuiControl *)GetWindowLongPtrW(hwnd, GWLP_USERDATA);
    if (window && message == WM_CLOSE) {
        destroy_control(window);
        return 0;
    }
    if (window && message == WM_SIZE) {
        resize_window(window);
        return 0;
    }
    if (window && message == WM_COMMAND && value) {
        GuiControl *control = find_window_control((HWND)value);
        if (control && control->root == window) {
            unsigned notification = HIWORD(details);
            if ((control->kind == BUTTON || control->kind == CHECKBOX) && notification == BN_CLICKED)
                queue_event(control, control->event);
            if (control->kind == LIST && notification == LBN_SELCHANGE)
                queue_event(control, control->event);
            if (control->kind == LIST && notification == LBN_DBLCLK &&
                SendMessageW(control->hwnd, LB_GETCURSEL, 0, 0) != LB_ERR)
                queue_event(control, control->activation);
        }
        return 0;
    }
    if (window && message == WM_DRAWITEM && value) {
        const DRAWITEMSTRUCT *item = (const DRAWITEMSTRUCT *)value;
        GuiControl *control = find_window_control(item->hwndItem);
        if (control && control->kind == IMAGE && control->root == window) {
            paint_image(control, item);
            return TRUE;
        }
    }
    return DefWindowProcW(hwnd, message, details, value);
}

static int initialize(void) {
    if (initialized) return 1;
    INITCOMMONCONTROLSEX groups = {sizeof groups, ICC_PROGRESS_CLASS};
    if (!InitCommonControlsEx(&groups)) return 0;
    WNDCLASSW type = {0};
    type.lpfnWndProc = window_proc;
    type.hInstance = GetModuleHandleW(NULL);
    type.hCursor = LoadCursorW(NULL, MAKEINTRESOURCEW(32512));
    type.hbrBackground = (HBRUSH)(COLOR_WINDOW + 1);
    type.lpszClassName = window_class;
    if (!RegisterClassW(&type) && GetLastError() != ERROR_CLASS_ALREADY_EXISTS) return 0;
    font = CreateFontW(-16, 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET, 0, 0,
                       CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Segoe UI");
    if (!font) return 0;
    if (atexit(cleanup) != 0) {
        DeleteObject(font);
        font = NULL;
        return 0;
    }
    initialized = 1;
    return 1;
}

static GuiControl *create_control(int kind, GuiControl *parent) {
    if (next_handle == INT64_MAX) return NULL;
    GuiControl *control = calloc(1, sizeof *control);
    if (!control) return NULL;
    control->handle = ++next_handle;
    control->kind = kind;
    control->parent = parent;
    control->root = parent ? parent->root : control;
    return control;
}

static int64_t open_window(const wchar_t *title, int width, int height) {
    if (!initialize()) return -1;
    GuiControl *window = create_control(WINDOW, NULL);
    if (!window) return -1;
    window->state = calloc(1, sizeof *window->state);
    if (!window->state) {
        free(window);
        return -1;
    }
    DWORD style = WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN;
    RECT rectangle = {0, 0, width, height};
    AdjustWindowRectEx(&rectangle, style, FALSE, 0);
    window->hwnd = CreateWindowExW(0, window_class, title, style, CW_USEDEFAULT, CW_USEDEFAULT,
                                  rectangle.right - rectangle.left, rectangle.bottom - rectangle.top,
                                  NULL, NULL, GetModuleHandleW(NULL), window);
    if (!window->hwnd) {
        free(window->state);
        free(window);
        return -1;
    }
    remember(window);
    ShowWindow(window->hwnd, SW_SHOW);
    return window->handle;
}

static int64_t add_control(GuiControl *parent, int kind, int64_t option, const wchar_t *text) {
    if (!parent || !is_container(parent)) return -1;
    GuiControl *control = create_control(kind, parent);
    if (!control) return -1;
    if (kind == PANEL) {
        control->direction = (int)option;
    } else {
        static const wchar_t *const classes[] = {
            NULL, L"STATIC", L"BUTTON", L"EDIT", L"BUTTON", L"LISTBOX", PROGRESS_CLASSW, NULL, L"STATIC",
        };
        static const DWORD styles[] = {
            0, SS_LEFT | SS_ENDELLIPSIS, WS_TABSTOP | BS_PUSHBUTTON,
            WS_TABSTOP | ES_AUTOHSCROLL, WS_TABSTOP | BS_AUTOCHECKBOX,
            WS_TABSTOP | WS_HSCROLL | WS_VSCROLL | LBS_NOTIFY | LBS_NOINTEGRALHEIGHT,
            PBS_SMOOTH, 0, SS_OWNERDRAW,
        };
        DWORD border = kind == ENTRY || kind == LIST ? WS_EX_CLIENTEDGE : 0;
        control->event = option;
        control->hwnd = CreateWindowExW(border, classes[kind], text, WS_CHILD | WS_VISIBLE | styles[kind],
                                        0, 0, 1, 1, parent->root->hwnd, NULL, GetModuleHandleW(NULL), NULL);
        if (!control->hwnd) {
            free(control);
            return -1;
        }
        SendMessageW(control->hwnd, WM_SETFONT, (WPARAM)font, FALSE);
        if ((kind == ENTRY || kind == LIST) &&
            !SetWindowSubclass(control->hwnd, control_keys, 1, (DWORD_PTR)control)) {
            DestroyWindow(control->hwnd);
            free(control);
            return -1;
        }
    }
    remember(control);
    resize_window(control->root);
    return control->handle;
}

static int64_t window_event(int64_t handle, int64_t timeout) {
    ULONGLONG start = GetTickCount64();
    for (;;) {
        MSG message;
        for (int i = 0; i < 64 && PeekMessageW(&message, NULL, 0, 0, PM_REMOVE); ++i) {
            if (message.message == WM_QUIT) return -2;
            if (message.message == WM_KEYDOWN && message.wParam == VK_TAB && message.hwnd &&
                IsDialogMessageW(GetAncestor(message.hwnd, GA_ROOT), &message)) continue;
            TranslateMessage(&message);
            DispatchMessageW(&message);
        }
        GuiControl *window = find_control(handle);
        if (!window || window->kind != WINDOW) return -2;
        GuiWindow *state = window->state;
        if (state->count) {
            int64_t event = state->events[state->head];
            state->head = (state->head + 1) % EVENT_CAPACITY;
            --state->count;
            return event;
        }
        ULONGLONG elapsed = GetTickCount64() - start;
        if (timeout >= 0 && elapsed >= (ULONGLONG)timeout) return 0;
        DWORD wait = timeout < 0 ? INFINITE : (DWORD)(timeout - (int64_t)elapsed);
        DWORD status = MsgWaitForMultipleObjectsEx(0, NULL, wait, QS_ALLINPUT, MWMO_INPUTAVAILABLE);
        if (status == WAIT_TIMEOUT) return 0;
        if (status == WAIT_FAILED) return -1;
    }
}

static int64_t next_point(const wchar_t **input) {
    unsigned first = (unsigned)*(*input)++;
    if (first >= 0xd800 && first <= 0xdbff) {
        unsigned second = (unsigned)**input;
        if (second < 0xdc00 || second > 0xdfff) return -1;
        ++*input;
        return 0x10000 + ((first - 0xd800) << 10) + second - 0xdc00;
    }
    return first >= 0xdc00 && first <= 0xdfff ? -1 : (int64_t)first;
}

static int64_t copy_points(const wchar_t *text, int64_t *output, int64_t capacity) {
    int64_t length = 0;
    for (const wchar_t *cursor = text; *cursor; ++length) {
        if (next_point(&cursor) < 0) return -1;
        if (length >= capacity - 1) return -2;
    }
    for (int64_t i = 0; i < length; ++i) output[i] = next_point(&text);
    output[length] = 0;
    return length;
}

static int64_t read_text(GuiControl *control, int64_t row, int64_t *output, int64_t capacity) {
    HWND hwnd = control->hwnd;
    int count;
    if (control->kind == ENTRY) {
        count = GetWindowTextLengthW(hwnd);
    } else {
        count = (int)SendMessageW(hwnd, LB_GETTEXTLEN, (WPARAM)row, 0);
        if (count == LB_ERR) return -1;
    }
    wchar_t *contents = calloc((size_t)count + 1, sizeof *contents);
    if (!contents) return -1;
    int64_t result;
    if (control->kind == ENTRY) {
        GetWindowTextW(hwnd, contents, count + 1);
        result = copy_points(contents, output, capacity);
    } else if (SendMessageW(hwnd, LB_GETTEXT, (WPARAM)row, (LPARAM)contents) != LB_ERR) {
        result = copy_points(contents, output, capacity);
    } else {
        result = -1;
    }
    free(contents);
    return result;
}

static int64_t append_row(HWND rows, const wchar_t *text) {
    LRESULT index = SendMessageW(rows, LB_ADDSTRING, 0, (LPARAM)text);
    if (index < 0) return -1;
    HDC dc = GetDC(rows);
    if (!dc) return index;
    HGDIOBJ saved = SelectObject(dc, font);
    SIZE width;
    if (GetTextExtentPoint32W(dc, text, (int)wcslen(text), &width) &&
        width.cx + 12 > SendMessageW(rows, LB_GETHORIZONTALEXTENT, 0, 0))
        SendMessageW(rows, LB_SETHORIZONTALEXTENT, width.cx + 12, 0);
    if (saved) SelectObject(dc, saved);
    ReleaseDC(rows, dc);
    return index;
}

static int64_t pick_file(GuiControl *window, int save, const wchar_t *suggestion,
                         int64_t *output, int64_t capacity) {
    wchar_t path[32768] = {0};
    size_t size = wcslen(suggestion);
    memcpy(path, suggestion, (size + 1) * sizeof *path);
    GuiWindow *state = window->state;
    OPENFILENAMEW dialog = {0};
    dialog.lStructSize = sizeof dialog;
    dialog.hwndOwner = window->hwnd;
    dialog.lpstrFile = path;
    dialog.nMaxFile = (DWORD)(sizeof path / sizeof *path);
    dialog.lpstrInitialDir = state->last_directory;
    dialog.Flags = OFN_EXPLORER | OFN_NOCHANGEDIR | OFN_PATHMUSTEXIST |
                   (save ? OFN_OVERWRITEPROMPT : OFN_FILEMUSTEXIST);
    BOOL selected = save ? GetSaveFileNameW(&dialog) : GetOpenFileNameW(&dialog);
    if (!selected) return CommDlgExtendedError() ? -1 : 0;
    if (dialog.nFileOffset) {
        size_t directory_length = dialog.nFileOffset;
        wchar_t *folder = calloc(directory_length + 1, sizeof *folder);
        if (folder) {
            memcpy(folder, path, directory_length * sizeof *folder);
            free(state->last_directory);
            state->last_directory = folder;
        }
    }
    return copy_points(path, output, capacity);
}

static HBITMAP load_thumbnail(const wchar_t *path) {
    WIN32_FILE_ATTRIBUTE_DATA file;
    if (!GetFileAttributesExW(path, GetFileExInfoStandard, &file) ||
        (file.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) || file.nFileSizeHigh ||
        file.nFileSizeLow > 8 * 1024 * 1024) return NULL;
    if (!com_initialized) {
        HRESULT status = CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);
        if (FAILED(status)) return NULL;
        com_initialized = 1;
    }
    IWICImagingFactory *factory = NULL;
    IWICBitmapDecoder *decoder = NULL;
    IWICBitmapFrameDecode *first = NULL;
    IWICBitmapScaler *scaled = NULL;
    IWICFormatConverter *converted = NULL;
    HBITMAP bitmap = NULL;
    void *pixels = NULL;
    UINT width, height;
    GUID format;
    if (FAILED(CoCreateInstance(&CLSID_WICImagingFactory, NULL, CLSCTX_INPROC_SERVER,
                                &IID_IWICImagingFactory, (void **)&factory)) ||
        FAILED(IWICImagingFactory_CreateDecoderFromFilename(factory, path, NULL, GENERIC_READ,
                                                            WICDecodeMetadataCacheOnDemand, &decoder)) ||
        FAILED(IWICBitmapDecoder_GetContainerFormat(decoder, &format)) ||
        (!IsEqualGUID(&format, &GUID_ContainerFormatPng) && !IsEqualGUID(&format, &GUID_ContainerFormatGif)) ||
        FAILED(IWICBitmapDecoder_GetFrame(decoder, 0, &first)) ||
        FAILED(IWICBitmapFrameDecode_GetSize(first, &width, &height)) ||
        !width || !height || width > 4096 || height > 4096) goto finish;

    IWICBitmapSource *picture = (IWICBitmapSource *)first;
    if (width > PREVIEW_WIDTH || height > PREVIEW_HEIGHT) {
        UINT scaled_width = width, scaled_height = height;
        if (scaled_width > PREVIEW_WIDTH) {
            scaled_height = maximum(1, (int)(scaled_height * PREVIEW_WIDTH / scaled_width));
            scaled_width = PREVIEW_WIDTH;
        }
        if (scaled_height > PREVIEW_HEIGHT) {
            scaled_width = maximum(1, (int)(scaled_width * PREVIEW_HEIGHT / scaled_height));
            scaled_height = PREVIEW_HEIGHT;
        }
        if (FAILED(IWICImagingFactory_CreateBitmapScaler(factory, &scaled)) ||
            FAILED(IWICBitmapScaler_Initialize(scaled, picture, scaled_width, scaled_height,
                                               WICBitmapInterpolationModeFant))) goto finish;
        picture = (IWICBitmapSource *)scaled;
        width = scaled_width;
        height = scaled_height;
    }
    if (FAILED(IWICImagingFactory_CreateFormatConverter(factory, &converted)) ||
        FAILED(IWICFormatConverter_Initialize(converted, picture, &GUID_WICPixelFormat32bppBGR,
                                              WICBitmapDitherTypeNone, NULL, 0.0, WICBitmapPaletteTypeCustom)))
        goto finish;
    BITMAPINFO info = {0};
    info.bmiHeader.biSize = sizeof info.bmiHeader;
    info.bmiHeader.biWidth = (LONG)width;
    info.bmiHeader.biHeight = -(LONG)height;
    info.bmiHeader.biPlanes = 1;
    info.bmiHeader.biBitCount = 32;
    info.bmiHeader.biCompression = BI_RGB;
    bitmap = CreateDIBSection(NULL, &info, DIB_RGB_COLORS, &pixels, NULL, 0);
    if (bitmap && FAILED(IWICFormatConverter_CopyPixels(converted, NULL, width * 4, width * height * 4, pixels))) {
        DeleteObject(bitmap);
        bitmap = NULL;
    }
finish:
    if (converted) IWICFormatConverter_Release(converted);
    if (scaled) IWICBitmapScaler_Release(scaled);
    if (first) IWICBitmapFrameDecode_Release(first);
    if (decoder) IWICBitmapDecoder_Release(decoder);
    if (factory) IWICImagingFactory_Release(factory);
    return bitmap;
}

static int set_image(GuiControl *control, const wchar_t *path) {
    HBITMAP image = *path ? load_thumbnail(path) : NULL;
    if (*path && !image) return -1;
    if (control->image) DeleteObject(control->image);
    control->image = image;
    InvalidateRect(control->hwnd, NULL, TRUE);
    return 0;
}

int64_t y_win_gui_call(int64_t *memory, const int64_t *args, int64_t service,
                       int64_t a, int64_t b, int64_t c, const char *text) {
    wchar_t wide[2049];
    wide[0] = 0;
    if (*text && !MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text, -1, wide,
                                     (int)(sizeof wide / sizeof *wide))) return -1;
    if (service == 48) return open_window(wide, (int)a, (int)b);
    if (service == 50 || service == 51 || service == 106)
        return window_event(a, service == 51 ? -1 : b);
    GuiControl *control = find_control(a);
    if (!control) return -1;
    HWND hwnd = control->hwnd;
    int kind = control->kind;
    switch (service) {
    case 49:
        return add_control(control, (int)b, c, wide);
    case 52:
    case 54:
        if ((service == 52) != (kind == WINDOW)) return -1;
        {
            GuiControl *root = control->root;
            destroy_control(control);
            if (service == 54) resize_window(root);
        }
        return 0;
    case 53:
        if (kind != LABEL && kind != BUTTON && kind != CHECKBOX && kind != ENTRY) return -1;
        if (!SetWindowTextW(hwnd, wide)) return -1;
        if (kind != ENTRY) resize_window(control->root);
        return 0;
    case 55:
        if (kind != BUTTON && kind != CHECKBOX) return -1;
        if (IsWindowEnabled(hwnd)) {
            if (kind == CHECKBOX) {
                int checked = SendMessageW(hwnd, BM_GETCHECK, 0, 0) == BST_CHECKED;
                SendMessageW(hwnd, BM_SETCHECK, checked ? BST_UNCHECKED : BST_CHECKED, 0);
            }
            queue_event(control, control->event);
        }
        return 0;
    case 56:
        return kind == ENTRY ? read_text(control, 0, memory + args[1], b) : -1;
    case 57:
        return kind == CHECKBOX ? SendMessageW(hwnd, BM_GETCHECK, 0, 0) == BST_CHECKED : -1;
    case 58:
        if (kind != CHECKBOX) return -1;
        SendMessageW(hwnd, BM_SETCHECK, b ? BST_CHECKED : BST_UNCHECKED, 0);
        return 0;
    case 59:
        return kind == LIST ? append_row(hwnd, wide) : -1;
    case 60:
        if (kind != LIST) return -1;
        SendMessageW(hwnd, LB_RESETCONTENT, 0, 0);
        SendMessageW(hwnd, LB_SETHORIZONTALEXTENT, 0, 0);
        return 0;
    case 61: {
        if (kind != LIST) return -1;
        LRESULT row = SendMessageW(hwnd, LB_GETCURSEL, 0, 0);
        return row == LB_ERR ? -2 : row;
    }
    case 62:
        if (kind != LIST || b >= SendMessageW(hwnd, LB_GETCOUNT, 0, 0)) return -1;
        return SendMessageW(hwnd, LB_SETCURSEL, (WPARAM)b, 0) == LB_ERR ? -1 : 0;
    case 63:
        return kind == LIST ? read_text(control, b, memory + args[2], c) : -1;
    case 101:
        if (kind != PROGRESS) return -1;
        SendMessageW(hwnd, PBM_SETRANGE32, 0, (LPARAM)c);
        SendMessageW(hwnd, PBM_SETPOS, (WPARAM)b, 0);
        return 0;
    case 108:
        if (kind != ENTRY && kind != BUTTON && kind != CHECKBOX) return -1;
        EnableWindow(hwnd, b != 0);
        return 0;
    case 110:
        if (kind != ENTRY || !IsWindowEnabled(hwnd)) return -1;
        SetFocus(hwnd);
        return 0;
    case 113:
        return kind == WINDOW ? pick_file(control, (int)b, wide, memory + args[4], c) : -1;
    case 114:
        return kind == IMAGE ? set_image(control, wide) : -1;
    case 123:
        if (kind != LIST) return -1;
        control->activation = b;
        return 0;
    default:
        return -1;
    }
}
