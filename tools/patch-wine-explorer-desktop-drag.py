#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Wine explorer: opt-in movable Windows desktop shortcuts with snap-to-grid and persistence (build 1006).

Discord #ideas #3 (owner promised "next update"): allow dragging Windows desktop shortcut icons
and remembering their positions across sessions.

Safety & isolation:
  - Strictly opt-in via env.MADEIRA_DESKTOP_MOVABLE_ICONS=1 (default OFF). When unset or 0,
    stock Wine desktop layout, hit-testing, painting, and mouse message handling are unchanged.
  - Adds CRITICAL_SECTION launchers_cs protecting launchers[] between the UI thread and
    watch_desktop_folders(), and cancels any active drag if the dragged shortcut is deleted.
  - Preserves double-click launch by requiring pointer motion past SM_CXDRAG/SM_CYDRAG (min 6 px)
    before entering drag mode, and copies the launcher path out before ShellExecuteW.
  - Persists snapped (x, y) positions per shortcut filename under
    HKCU\\Software\\Wine\\Explorer\\Desktops\\Default\\IconPositions (REG_SZ "x,y").

Idempotent; fails by name when an anchor moved.
Usage: patch-wine-explorer-desktop-drag.py WINE-DIR
"""
from pathlib import Path
import sys

MARKER = "madeira-bcd: desktop-movable-icons"
FILE = "programs/explorer/desktop.c"

STRUCT_OLD = """struct launcher
{
    WCHAR *path;
    HICON  icon;
    WCHAR *title;
};

static WCHAR *desktop_folder;
static WCHAR *desktop_folder_public;

static int icon_cx, icon_cy, icon_offset_cx, icon_offset_cy;
static int title_cx, title_cy, title_offset_cx, title_offset_cy;
static int desktop_width, launcher_size, launchers_per_row;

static struct launcher **launchers;
static unsigned int nb_launchers, nb_allocated;
"""

STRUCT_NEW = """struct launcher
{
    WCHAR *path;
    HICON  icon;
    WCHAR *title;
    /* """ + MARKER + """ (build 1006, Discord #ideas #3) */
    int    x, y;
    BOOL   has_pos;
};

static WCHAR *desktop_folder;
static WCHAR *desktop_folder_public;

static int icon_cx, icon_cy, icon_offset_cx, icon_offset_cy;
static int title_cx, title_cy, title_offset_cx, title_offset_cy;
static int desktop_width, desktop_height, launcher_size, launchers_per_row;

static struct launcher **launchers;
static unsigned int nb_launchers, nb_allocated;
static CRITICAL_SECTION launchers_cs;
static BOOL launchers_cs_ready;
static struct launcher *drag_launcher;
static BOOL drag_pending, drag_active;
static int drag_start_x, drag_start_y, drag_off_x, drag_off_y;

static BOOL desktop_movable_icons_enabled(void)
{
    static int cached = -1;
    if (cached < 0)
    {
        WCHAR val[8] = {0};
        DWORD len = GetEnvironmentVariableW( L"MADEIRA_DESKTOP_MOVABLE_ICONS", val, ARRAY_SIZE(val) );
        cached = (len == 1 && val[0] == L'1') ? 1 : 0;
    }
    return cached == 1;
}

static const WCHAR *launcher_pos_key_name( const WCHAR *path )
{
    const WCHAR *slash = wcsrchr( path, L'\\\\' );
    return slash && slash[1] ? slash + 1 : path;
}

static int clamp_icon_coord( int v, int limit )
{
    int max_v = limit - launcher_size;
    if (max_v < 0) max_v = 0;
    if (v < 0) return 0;
    if (v > max_v) return max_v;
    return v;
}

static int snap_icon_coord( int v, int limit )
{
    int cell = launcher_size > 0 ? launcher_size : 1;
    int snapped = ((v + cell / 2) / cell) * cell;
    return clamp_icon_coord( snapped, limit );
}

static BOOL load_launcher_pos( const WCHAR *path, int *out_x, int *out_y )
{
    HKEY key;
    WCHAR buf[64];
    DWORD type = 0, size = sizeof(buf);
    WCHAR *end1 = NULL, *end2 = NULL;
    long x, y;

    if (RegOpenKeyExW( HKEY_CURRENT_USER, L"Software\\\\Wine\\\\Explorer\\\\Desktops\\\\Default\\\\IconPositions",
                       0, KEY_READ, &key ) != ERROR_SUCCESS)
        return FALSE;
    if (RegQueryValueExW( key, launcher_pos_key_name( path ), NULL, &type, (BYTE *)buf, &size ) != ERROR_SUCCESS ||
        type != REG_SZ || size < sizeof(WCHAR))
    {
        RegCloseKey( key );
        return FALSE;
    }
    RegCloseKey( key );
    buf[ARRAY_SIZE(buf) - 1] = 0;
    x = wcstol( buf, &end1, 10 );
    if (!end1 || *end1 != L',') return FALSE;
    y = wcstol( end1 + 1, &end2, 10 );
    if (!end2 || end2 == end1 + 1) return FALSE;
    *out_x = clamp_icon_coord( (int)x, desktop_width );
    *out_y = clamp_icon_coord( (int)y, desktop_height );
    return TRUE;
}

static void save_launcher_pos( const WCHAR *path, int x, int y )
{
    HKEY key;
    WCHAR buf[64];
    int n;

    if (RegCreateKeyExW( HKEY_CURRENT_USER, L"Software\\\\Wine\\\\Explorer\\\\Desktops\\\\Default\\\\IconPositions",
                         0, NULL, 0, KEY_WRITE, NULL, &key, NULL ) != ERROR_SUCCESS)
        return;
    n = swprintf( buf, ARRAY_SIZE(buf), L"%d,%d", x, y );
    if (n > 0)
        RegSetValueExW( key, launcher_pos_key_name( path ), 0, REG_SZ,
                        (const BYTE *)buf, (DWORD)((n + 1) * sizeof(WCHAR)) );
    RegCloseKey( key );
}

static BOOL grid_cell_occupied( int x, int y, const struct launcher *ignore )
{
    unsigned int i;
    for (i = 0; i < nb_launchers; i++)
    {
        if (launchers[i] == ignore || !launchers[i]->has_pos) continue;
        if (abs( launchers[i]->x - x ) < launcher_size / 2 &&
            abs( launchers[i]->y - y ) < launcher_size / 2)
            return TRUE;
    }
    return FALSE;
}

static void assign_default_launcher_pos( struct launcher *launcher, unsigned int slot_hint )
{
    unsigned int cols = launchers_per_row ? (unsigned int)launchers_per_row : 1;
    unsigned int k;
    for (k = slot_hint; k < slot_hint + nb_launchers + cols + 4; k++)
    {
        int x = clamp_icon_coord( (int)((k % cols) * (unsigned int)launcher_size), desktop_width );
        int y = clamp_icon_coord( (int)((k / cols) * (unsigned int)launcher_size), desktop_height );
        if (!grid_cell_occupied( x, y, launcher ))
        {
            launcher->x = x;
            launcher->y = y;
            launcher->has_pos = TRUE;
            return;
        }
    }
    launcher->x = clamp_icon_coord( (int)((slot_hint % cols) * (unsigned int)launcher_size), desktop_width );
    launcher->y = clamp_icon_coord( (int)((slot_hint / cols) * (unsigned int)launcher_size), desktop_height );
    launcher->has_pos = TRUE;
}
"""

RECTS_OLD = """static RECT get_icon_rect( unsigned int index )
{
    RECT rect;
    unsigned int row = index / launchers_per_row;
    unsigned int col = index % launchers_per_row;

    rect.left   = col * launcher_size + icon_offset_cx;
    rect.right  = rect.left + icon_cx;
    rect.top    = row * launcher_size + icon_offset_cy;
    rect.bottom = rect.top + icon_cy;
    return rect;
}

static RECT get_title_rect( unsigned int index )
{
    RECT rect;
    unsigned int row = index / launchers_per_row;
    unsigned int col = index % launchers_per_row;

    rect.left   = col * launcher_size + title_offset_cx;
    rect.right  = rect.left + title_cx;
    rect.top    = row * launcher_size + title_offset_cy;
    rect.bottom = rect.top + title_cy;
    return rect;
}

static const struct launcher *launcher_from_point( int x, int y )
{
    RECT icon, title;
    unsigned int index;

    if (!nb_launchers) return NULL;
    index = x / launcher_size + (y / launcher_size) * launchers_per_row;
    if (index >= nb_launchers) return NULL;

    icon = get_icon_rect( index );
    title = get_title_rect( index );
    if ((x < icon.left || x > icon.right || y < icon.top || y > icon.bottom) &&
        (x < title.left || x > title.right || y < title.top || y > title.bottom)) return NULL;
    return launchers[index];
}

static void draw_launchers( HDC hdc, RECT update_rect )
{
    COLORREF color = SetTextColor( hdc, RGB(255,255,255) ); /* FIXME: depends on background color */
    int mode = SetBkMode( hdc, TRANSPARENT );
    unsigned int i;
    LOGFONTW lf;
    HFONT font;

    SystemParametersInfoW( SPI_GETICONTITLELOGFONT, sizeof(lf), &lf, 0 );
    font = SelectObject( hdc, CreateFontIndirectW( &lf ) );

    for (i = 0; i < nb_launchers; i++)
    {
        RECT dummy, icon = get_icon_rect( i ), title = get_title_rect( i );

        if (IntersectRect( &dummy, &icon, &update_rect ))
            DrawIconEx( hdc, icon.left, icon.top, launchers[i]->icon, icon_cx, icon_cy,
                        0, 0, DI_DEFAULTSIZE|DI_NORMAL );

        if (IntersectRect( &dummy, &title, &update_rect ))
            DrawTextW( hdc, launchers[i]->title, -1, &title,
                       DT_CENTER|DT_WORDBREAK|DT_EDITCONTROL|DT_END_ELLIPSIS );
    }

    font = SelectObject( hdc, font );
    DeleteObject( font );
    SetTextColor( hdc, color );
    SetBkMode( hdc, mode );
}
"""

RECTS_NEW = """static void get_launcher_origin( unsigned int index, int *ox, int *oy )
{
    if (desktop_movable_icons_enabled() && launchers[index]->has_pos)
    {
        *ox = launchers[index]->x;
        *oy = launchers[index]->y;
        return;
    }
    *ox = (int)((index % launchers_per_row) * launcher_size);
    *oy = (int)((index / launchers_per_row) * launcher_size);
}

static RECT get_icon_rect( unsigned int index )
{
    RECT rect;
    int ox, oy;
    get_launcher_origin( index, &ox, &oy );

    rect.left   = ox + icon_offset_cx;
    rect.right  = rect.left + icon_cx;
    rect.top    = oy + icon_offset_cy;
    rect.bottom = rect.top + icon_cy;
    return rect;
}

static RECT get_title_rect( unsigned int index )
{
    RECT rect;
    int ox, oy;
    get_launcher_origin( index, &ox, &oy );

    rect.left   = ox + title_offset_cx;
    rect.right  = rect.left + title_cx;
    rect.top    = oy + title_offset_cy;
    rect.bottom = rect.top + title_cy;
    return rect;
}

static struct launcher *launcher_from_point_locked( int x, int y, int *out_ox, int *out_oy )
{
    RECT icon, title;
    unsigned int index;

    if (!nb_launchers) return NULL;
    if (desktop_movable_icons_enabled())
    {
        unsigned int i;
        for (i = nb_launchers; i-- > 0; )
        {
            icon = get_icon_rect( i );
            title = get_title_rect( i );
            if ((x >= icon.left && x <= icon.right && y >= icon.top && y <= icon.bottom) ||
                (x >= title.left && x <= title.right && y >= title.top && y <= title.bottom))
            {
                if (out_ox && out_oy) get_launcher_origin( i, out_ox, out_oy );
                return launchers[i];
            }
        }
        return NULL;
    }
    if (x < 0 || y < 0) return NULL;
    index = x / launcher_size + (y / launcher_size) * launchers_per_row;
    if (index >= nb_launchers) return NULL;

    icon = get_icon_rect( index );
    title = get_title_rect( index );
    if ((x < icon.left || x > icon.right || y < icon.top || y > icon.bottom) &&
        (x < title.left || x > title.right || y < title.top || y > title.bottom)) return NULL;
    if (out_ox && out_oy) get_launcher_origin( index, out_ox, out_oy );
    return launchers[index];
}

static void draw_launchers( HDC hdc, RECT update_rect )
{
    COLORREF color = SetTextColor( hdc, RGB(255,255,255) ); /* FIXME: depends on background color */
    int mode = SetBkMode( hdc, TRANSPARENT );
    unsigned int i;
    LOGFONTW lf;
    HFONT font;

    SystemParametersInfoW( SPI_GETICONTITLELOGFONT, sizeof(lf), &lf, 0 );
    font = SelectObject( hdc, CreateFontIndirectW( &lf ) );

    if (launchers_cs_ready) EnterCriticalSection( &launchers_cs );
    for (i = 0; i < nb_launchers; i++)
    {
        RECT dummy, icon = get_icon_rect( i ), title = get_title_rect( i );

        if (IntersectRect( &dummy, &icon, &update_rect ))
            DrawIconEx( hdc, icon.left, icon.top, launchers[i]->icon, icon_cx, icon_cy,
                        0, 0, DI_DEFAULTSIZE|DI_NORMAL );

        if (IntersectRect( &dummy, &title, &update_rect ))
            DrawTextW( hdc, launchers[i]->title, -1, &title,
                       DT_CENTER|DT_WORDBREAK|DT_EDITCONTROL|DT_END_ELLIPSIS );
    }
    if (launchers_cs_ready) LeaveCriticalSection( &launchers_cs );

    font = SelectObject( hdc, font );
    DeleteObject( font );
    SetTextColor( hdc, color );
    SetBkMode( hdc, mode );
}
"""

ADD_RM_OLD = """static BOOL add_launcher( const WCHAR *folder, const WCHAR *filename, int len_filename )
{
    struct launcher *launcher;
    IShellLinkW *link;

    if (nb_launchers == nb_allocated)
    {
        unsigned int count = nb_allocated * 2;
        struct launcher **tmp = realloc( launchers, count * sizeof(*tmp) );
        if (!tmp) return FALSE;
        launchers = tmp;
        nb_allocated = count;
    }

    if (!(launcher = malloc( sizeof(*launcher) ))) return FALSE;
    if (!(launcher->path = append_path( folder, filename, len_filename ))) goto error;
    if (!(link = load_shelllink( launcher->path ))) goto error;

    launcher->icon = extract_icon( link );
    launcher->title = build_title( filename, len_filename );
    IShellLinkW_Release( link );
    if (launcher->icon && launcher->title)
    {
        launchers[nb_launchers++] = launcher;
        return TRUE;
    }
    free( launcher->title );
    DestroyIcon( launcher->icon );

error:
    free( launcher->path );
    free( launcher );
    return FALSE;
}

static void free_launcher( struct launcher *launcher )
{
    DestroyIcon( launcher->icon );
    free( launcher->path );
    free( launcher->title );
    free( launcher );
}

static BOOL remove_launcher( const WCHAR *folder, const WCHAR *filename, int len_filename )
{
    UINT i;
    WCHAR *path;
    BOOL ret = FALSE;

    if (!(path = append_path( folder, filename, len_filename ))) return FALSE;
    for (i = 0; i < nb_launchers; i++)
    {
        if (!wcsicmp( launchers[i]->path, path ))
        {
            free_launcher( launchers[i] );
            if (--nb_launchers)
                memmove( &launchers[i], &launchers[i + 1], sizeof(launchers[i]) * (nb_launchers - i) );
            ret = TRUE;
            break;
        }
    }
    free( path );
    return ret;
}
"""

ADD_RM_NEW = """static BOOL add_launcher( const WCHAR *folder, const WCHAR *filename, int len_filename )
{
    struct launcher *launcher;
    IShellLinkW *link;

    if (!(launcher = calloc( 1, sizeof(*launcher) ))) return FALSE;
    if (!(launcher->path = append_path( folder, filename, len_filename ))) goto error;
    if (!(link = load_shelllink( launcher->path ))) goto error;

    launcher->icon = extract_icon( link );
    launcher->title = build_title( filename, len_filename );
    IShellLinkW_Release( link );
    if (launcher->icon && launcher->title)
    {
        if (launchers_cs_ready) EnterCriticalSection( &launchers_cs );
        if (nb_launchers == nb_allocated)
        {
            unsigned int count = nb_allocated ? nb_allocated * 2 : 2;
            struct launcher **tmp = realloc( launchers, count * sizeof(*tmp) );
            if (!tmp)
            {
                if (launchers_cs_ready) LeaveCriticalSection( &launchers_cs );
                free( launcher->title );
                DestroyIcon( launcher->icon );
                goto error;
            }
            launchers = tmp;
            nb_allocated = count;
        }
        if (desktop_movable_icons_enabled())
        {
            int px = 0, py = 0;
            if (load_launcher_pos( launcher->path, &px, &py ))
            {
                launcher->x = px;
                launcher->y = py;
                launcher->has_pos = TRUE;
            }
            else
            {
                assign_default_launcher_pos( launcher, nb_launchers );
            }
        }
        launchers[nb_launchers++] = launcher;
        if (launchers_cs_ready) LeaveCriticalSection( &launchers_cs );
        return TRUE;
    }
    free( launcher->title );
    DestroyIcon( launcher->icon );

error:
    free( launcher->path );
    free( launcher );
    return FALSE;
}

static void free_launcher( struct launcher *launcher )
{
    DestroyIcon( launcher->icon );
    free( launcher->path );
    free( launcher->title );
    free( launcher );
}

static BOOL remove_launcher( const WCHAR *folder, const WCHAR *filename, int len_filename )
{
    UINT i;
    WCHAR *path;
    BOOL ret = FALSE;

    if (!(path = append_path( folder, filename, len_filename ))) return FALSE;
    if (launchers_cs_ready) EnterCriticalSection( &launchers_cs );
    for (i = 0; i < nb_launchers; i++)
    {
        if (!wcsicmp( launchers[i]->path, path ))
        {
            if (drag_launcher == launchers[i])
            {
                drag_launcher = NULL;
                drag_pending = FALSE;
                drag_active = FALSE;
            }
            free_launcher( launchers[i] );
            if (--nb_launchers)
                memmove( &launchers[i], &launchers[i + 1], sizeof(launchers[i]) * (nb_launchers - i) );
            ret = TRUE;
            break;
        }
    }
    if (launchers_cs_ready) LeaveCriticalSection( &launchers_cs );
    free( path );
    return ret;
}
"""

INIT_OLD = """    desktop_width = GetSystemMetrics( SM_CXSCREEN );
    launchers_per_row = desktop_width / launcher_size;
    if (!launchers_per_row) launchers_per_row = 1;
"""

INIT_NEW = """    desktop_width = GetSystemMetrics( SM_CXSCREEN );
    desktop_height = GetSystemMetrics( SM_CYSCREEN );
    launchers_per_row = desktop_width / launcher_size;
    if (!launchers_per_row) launchers_per_row = 1;
    if (!launchers_cs_ready)
    {
        InitializeCriticalSection( &launchers_cs );
        launchers_cs_ready = TRUE;
    }
"""

WNDPROC_OLD = """    case WM_LBUTTONDBLCLK:
        if (!using_root)
        {
            const struct launcher *launcher = launcher_from_point( (short)LOWORD(lp), (short)HIWORD(lp) );
            if (launcher) ShellExecuteW( NULL, L"open", launcher->path, NULL, NULL, 0 );
        }
        return 0;
"""

WNDPROC_NEW = """    case WM_LBUTTONDOWN:
        if (!using_root && desktop_movable_icons_enabled())
        {
            int mx = (short)LOWORD(lp), my = (short)HIWORD(lp), ox = 0, oy = 0;
            struct launcher *hit;
            if (launchers_cs_ready) EnterCriticalSection( &launchers_cs );
            hit = launcher_from_point_locked( mx, my, &ox, &oy );
            drag_launcher = hit;
            drag_pending = (hit != NULL);
            drag_active = FALSE;
            drag_start_x = mx;
            drag_start_y = my;
            drag_off_x = mx - ox;
            drag_off_y = my - oy;
            if (launchers_cs_ready) LeaveCriticalSection( &launchers_cs );
            if (hit)
            {
                SetCapture( hwnd );
                return 0;
            }
        }
        break;

    case WM_MOUSEMOVE:
        if (!using_root && desktop_movable_icons_enabled() && drag_pending)
        {
            int mx = (short)LOWORD(lp), my = (short)HIWORD(lp);
            int thresh_x = GetSystemMetrics( SM_CXDRAG );
            int thresh_y = GetSystemMetrics( SM_CYDRAG );
            BOOL moved = FALSE;
            if (thresh_x < 6) thresh_x = 6;
            if (thresh_y < 6) thresh_y = 6;
            if (launchers_cs_ready) EnterCriticalSection( &launchers_cs );
            if (drag_launcher)
            {
                if (!drag_active &&
                    (abs( mx - drag_start_x ) >= thresh_x || abs( my - drag_start_y ) >= thresh_y))
                    drag_active = TRUE;
                if (drag_active)
                {
                    int nx = clamp_icon_coord( mx - drag_off_x, desktop_width );
                    int ny = clamp_icon_coord( my - drag_off_y, desktop_height );
                    if (!drag_launcher->has_pos || drag_launcher->x != nx || drag_launcher->y != ny)
                    {
                        drag_launcher->x = nx;
                        drag_launcher->y = ny;
                        drag_launcher->has_pos = TRUE;
                        moved = TRUE;
                    }
                }
            }
            if (launchers_cs_ready) LeaveCriticalSection( &launchers_cs );
            if (moved) InvalidateRect( hwnd, NULL, TRUE );
            return 0;
        }
        break;

    case WM_LBUTTONUP:
        if (!using_root && desktop_movable_icons_enabled() && drag_pending)
        {
            WCHAR save_path[MAX_PATH] = {0};
            int sx = 0, sy = 0;
            BOOL did_drag = FALSE;
            if (GetCapture() == hwnd) ReleaseCapture();
            if (launchers_cs_ready) EnterCriticalSection( &launchers_cs );
            if (drag_launcher && drag_active)
            {
                sx = snap_icon_coord( drag_launcher->x, desktop_width );
                sy = snap_icon_coord( drag_launcher->y, desktop_height );
                drag_launcher->x = sx;
                drag_launcher->y = sy;
                drag_launcher->has_pos = TRUE;
                lstrcpynW( save_path, drag_launcher->path, ARRAY_SIZE(save_path) );
                did_drag = TRUE;
            }
            drag_launcher = NULL;
            drag_pending = FALSE;
            drag_active = FALSE;
            if (launchers_cs_ready) LeaveCriticalSection( &launchers_cs );
            if (did_drag)
            {
                if (save_path[0]) save_launcher_pos( save_path, sx, sy );
                InvalidateRect( hwnd, NULL, TRUE );
            }
            return 0;
        }
        break;

    case WM_CAPTURECHANGED:
        if (drag_pending || drag_active)
        {
            if (launchers_cs_ready) EnterCriticalSection( &launchers_cs );
            drag_launcher = NULL;
            drag_pending = FALSE;
            drag_active = FALSE;
            if (launchers_cs_ready) LeaveCriticalSection( &launchers_cs );
        }
        break;

    case WM_LBUTTONDBLCLK:
        if (!using_root)
        {
            WCHAR open_path[MAX_PATH] = {0};
            const struct launcher *launcher;
            if (launchers_cs_ready) EnterCriticalSection( &launchers_cs );
            launcher = launcher_from_point_locked( (short)LOWORD(lp), (short)HIWORD(lp), NULL, NULL );
            if (launcher) lstrcpynW( open_path, launcher->path, ARRAY_SIZE(open_path) );
            if (launchers_cs_ready) LeaveCriticalSection( &launchers_cs );
            if (open_path[0]) ShellExecuteW( NULL, L"open", open_path, NULL, NULL, 0 );
        }
        return 0;
"""


def patch(src):
    if MARKER in src:
        for block, name in (
            (STRUCT_NEW, "struct/helpers"),
            (RECTS_NEW, "rects/draw"),
            (ADD_RM_NEW, "add/remove"),
            (INIT_NEW, "init"),
            (WNDPROC_NEW, "wndproc"),
        ):
            if block not in src:
                raise ValueError(f"partial or changed desktop-movable-icons patch ({name})")
        return src
    pairs = (
        (STRUCT_OLD, STRUCT_NEW, "struct launcher"),
        (RECTS_OLD, RECTS_NEW, "launcher rects/draw"),
        (ADD_RM_OLD, ADD_RM_NEW, "add/remove launcher"),
        (INIT_OLD, INIT_NEW, "initialize_launchers"),
        (WNDPROC_OLD, WNDPROC_NEW, "WM_LBUTTONDBLCLK"),
    )
    for old, _, name in pairs:
        if src.count(old) != 1:
            raise ValueError(f"anchor {name} not found once in {FILE} (Wine changed)")
    out = src
    for old, new, _ in pairs:
        out = out.replace(old, new, 1)
    return out


def main():
    if len(sys.argv) != 2:
        sys.exit("Usage: patch-wine-explorer-desktop-drag.py WINE-DIR")
    path = Path(sys.argv[1]) / FILE
    if not path.is_file():
        sys.exit(f"patch-wine-explorer-desktop-drag: {path} not found")
    source = path.read_text()
    try:
        result = patch(source)
    except ValueError as err:
        sys.exit(f"patch-wine-explorer-desktop-drag: {err}")
    if result == source:
        print("patch-wine-explorer-desktop-drag: already in")
    else:
        path.write_text(result)
        print("patch-wine-explorer-desktop-drag: patched")


if __name__ == "__main__":
    main()
