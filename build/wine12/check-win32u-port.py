#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Run BCD host fixtures against Wine 12 RC2's server and client-surface ABI."""
from pathlib import Path
import argparse, subprocess, tempfile
p=argparse.ArgumentParser()
p.add_argument('--engine', type=Path, required=True)
p.add_argument('--source', type=Path, default=Path.cwd())
args=p.parse_args()
engine=args.engine.resolve()
source=args.source.resolve()
folders=engine/'build/win32u-unix'
wine=engine/'wine'
def excerpt(s,a,b):
    offset=s.index(a)
    return s[offset:s.index(b,offset+len(a))]
def section(s,a):
    return excerpt(s,a,'\n}')+'\n}\n'
def run_fixture(filename,text,env=None):
    filename=source/'tests/host'/filename
    scope={'__file__':str(engine/'tests/host'/filename.name), '__name__':'__main__'}
    exec(compile(text,str(filename),'exec'),scope)
def run_c(name,code,opts=(),san='address,undefined'):
    with tempfile.TemporaryDirectory() as temp:
        temp=Path(temp)
        c=temp/(name+'.c')
        exe=temp/name
        c.write_text(code)
        subprocess.run(['cc','-std=gnu11','-Wall','-Wextra','-Werror','-Wno-unused-function','-Wno-unused-parameter','-Wno-unused-variable','-g','-pthread','-fno-sanitize-recover=all','-fsanitize='+san,*opts,str(c),'-o',str(exe)],check=True)
        subprocess.run([str(exe)],check=True,timeout=40)
# The first SCM_RIGHTS delivery needs a registered thread even on the
# injected socketpair path. RC2 also validates mapped views against the
# page size provided by each process, including a child.
ndis=(wine/'dlls/nsiproxy.sys/ndis.c').read_text()
if '*indices = if_nameindex()' not in section(ndis, 'static unsigned int update_if_table('):
    raise SystemExit('RC2 NSI interface list has no provider')
requests=(engine/'build/wineserver/request_ios.c').read_text()
windows = (engine/'build/wineserver/window_ios.c').read_text()
clear = 'memset( (void *)&shared->info, 0, sizeof(shared->info) );'
for field in ('desktop->top_window', 'desktop->msg_window'):
    start = windows.index('SHARED_WRITE_BEGIN( ' + field + '->shared, window_shm_t )')
    if clear not in windows[start:windows.index('SHARED_WRITE_END', start)]:
        raise SystemExit('Wine 12 desktop window metadata is not fully initialized')

client=(engine/'build/ntdll-unix/server_ios.c').read_text()
routes=requests.split('struct thread *thread = create_thread( -1, process, NULL );')
if len(routes)!=3 or not all(r.lstrip().startswith('if (thread) add_process_thread( process, thread );')
                            for r in routes[1:]):
    raise SystemExit('RC2 missing first-thread registration before descriptor transfer')
starts=client.split('SERVER_START_REQ( init_first_thread )')
if len(starts)!=3 or not all('req->page_size = getpagesize();' in
                            ' '.join(block.split('wine_server_call(', 1)[0].split()) for block in starts[1:]):
    raise SystemExit('RC2 needs the host page size on parent and child startup')
print('RC2 first-thread registration and page size passed for both routes')
# RC2 control panels pass flat parameter blocks, not raw guest handles.
hwnd = section((wine / 'dlls/wow64win/user.c').read_text(), 'NTSTATUS WINAPI wow64_NtUserCallHwndParam(')
flat = ('case NtUserCallHwndParam_GetPrivateData: case NtUserCallHwndParam_SetPrivateData: { '
        'C_ASSERT( sizeof(struct get_private_data_params) == 8 ); '
        'C_ASSERT( sizeof(struct set_private_data_params) == 16 ); '
        'C_ASSERT( offsetof(struct set_private_data_params, value) == 8 ); '
        'return NtUserCallHwndParam( hwnd, (UINT_PTR)guest_ptr32( param ), code );')
if flat not in ' '.join(hwnd.split()):
    raise SystemExit('RC2 private window data must translate the WoW64 parameter block')
# Exercise the final, overlaid sources. A successful build alone did not
# catch the shifted guest entry, or the new RC2 server field being zero.
for path, required in {
    'wine/dlls/ntdll/loader.c': ['if (NtCurrentTeb()->WowTebOffset) init_wow64( context );'],
    'wine/dlls/ntdll/unix/sync.c': ['if (count <= 0) return STATUS_INVALID_PARAMETER;'],
    'wine/dlls/wow64/virtual.c': ['*addr32 + (SIZE_T)*size32 > highest_user_address + 1'],
    'wine/dlls/wow64/wow64_private.h': ['guest_ptr32( from_attr->QoSPointer )', 'guest_ptr32( to_attr->QoSPointer )'],
    'wine/server/handle.c': ['ios_evt_record( obj, ios_evt_sync_of( obj ), IOS_EVT_CLOSE, -1 )'],
    'wine/server/event.c': ['memset( &event->ios, 0, sizeof(event->ios) )', 'IOS_EVT_CREATE, data->initial_state'],
    'wine/server/thread.c': ['context->cooperative = 0;', 'thread->is_system = req->is_system;'],
    'wine/server/winstation.c': ['shared->flags |= data.flags & (DF_WINE_VIRTUAL_DESKTOP | DF_WINE_ROOT_DESKTOP);',
                                  'set_input_desktop( winstation, desktop );'],
    'build/wineserver/fd_ios.c': ['ios_replace_readonly_link( name, O_TRUNC, access, options )',
                                  'dircache_changed();', 'FILE_PIPE_INFORMATION *info = get_req_data()'],
    'build/ntdll-unix/process_ios.c': ['if (self) exit_code = reply->exit_code;',
                                      'if (!ret && self && !handle && *exiting_flag) exit_process( exit_code );'],
    'build/wineserver/queue_ios.c': ['madeira_report_mouse_reader( desktop, foreground );'],
    'build/ntdll-unix/virtual_ios.c': ['verlen       = reply->ver_len;', 'total -= sizeof(*image_info) + verlen;',
                                      '(WCHAR *)((char *)(image_info + 1) + verlen)',
                                      'ios_fex_high_overlap( (ULONG_PTR)start, (ULONG_PTR)end ) && ios_wow_base()'],
}.items():
    code=(engine/path).read_text()
    for part in required:
        if part not in code:
            raise SystemExit(f'RC2 port regression in {path}: {part}')
thread=(engine/'build/ntdll-unix/thread_ios.c').read_text()
for mask in ['SET_THREAD_INFO_AFFINITY', 'SET_THREAD_INFO_GROUP_AFFINITY']:
    block=[b.split('SERVER_END_REQ;',1)[0] for b in thread.split('SERVER_START_REQ( set_thread_info )')[1:]
           if mask+';' in b.split('SERVER_END_REQ;',1)[0]]
    if len(block)!=1 or 'req->system_affinity = affinity_mask;' not in block[0]:
        raise SystemExit('RC2 incomplete affinity packet '+mask)
print('RC2 WoW64, affinity, desktop, event, file and input checks passed')
child=(source/'tests/host/check-child-desktop.py').read_text()
child=child.replace('struct ntuser_thread_info', 'struct user_thread_info').replace('NtUserGetThreadInfo', 'get_user_thread_info')
child=child.replace('struct user_thread_info { UINT top_window, msg_window; };','struct user_thread_info { HWND top_window, msg_window; };\n#define wine_server_ptr_handle(x) UlongToHandle(x)')
child=child.replace('thread_infos[1].msg_window == 0x10022', 'thread_infos[1].msg_window == (HWND)0x10022')
run_fixture('check-child-desktop.py',child)
vk=(source/'tests/host/check-vulkan-surface.py').read_text()
pre=excerpt(vk,"pre=r'''","'''").split("'''",1)[1]
pre=pre.replace('void *client_surface_create(UINT size,const struct client_surface_funcs *funcs,HWND hwnd) {', '''HWND get_client_surface_window(struct client_surface *client) {return client->hwnd;}
void *client_surface_create(const struct client_surface_funcs *funcs,HWND hwnd,int format,BOOL raw) {
    UINT size=funcs->size;
    assert(size>=sizeof(struct client_surface));''').replace('s->hwnd=hwnd;','s->hwnd=hwnd;s->format=format;s->raw=raw;')
driver=(folders/'driver_ios.c').read_text()
binding=section(driver,'static UINT nulldrv_VulkanInit(')
client=excerpt(driver,'static void nulldrv_surface_destroy(', 'static BOOL nulldrv_CreateWindowSurface(')
main=excerpt(vk,"main=r'''","'''").split("'''",1)[1]
main=main[:main.index(' struct client_surface *client=')]+r'''
 struct client_surface *client; VkSurfaceKHR s=(VkSurfaceKHR)1;
 allocation_fails=1;assert(!winios_CreateClientSurface((HWND)0x42,0,FALSE));
 allocation_fails=0;client=winios_CreateClientSurface((HWND)0x42,7,FALSE);
 assert(client && client->format==7 && client->funcs->size==sizeof(*client));
 assert(f->p_vulkan_surface_create(client,&instance,&s)==VK_ERROR_INCOMPATIBLE_DRIVER && !s);
 client_surface_release(client);
 client=winios_CreateClientSurface((HWND)0x42,0,TRUE);
 assert(client && client->raw && client->funcs->size==sizeof(*client));client_surface_release(client);
 client=winios_CreateClientSurface((HWND)0x42,0,FALSE);
 assert(client && client->funcs->size==sizeof(struct ios_vulkan_client_surface));
 missing_layer=1;assert(f->p_vulkan_surface_create(client,&instance,&s)==VK_ERROR_SURFACE_LOST_KHR && !s);
 missing_layer=0;surface_result=VK_ERROR_NATIVE_WINDOW_IN_USE_KHR;
 assert(f->p_vulkan_surface_create(client,&instance,&s)==VK_ERROR_NATIVE_WINDOW_IN_USE_KHR && !s);
 assert(retain_count==released);
 for(unsigned i=0;i<1000;i++) {
   surface_result=VK_SUCCESS;
   assert(f->p_vulkan_surface_create(client,&instance,&s)==VK_SUCCESS && s==(VkSurfaceKHR)0x99);
   assert(retain_count==released+1);client->funcs->update(client);client->funcs->present(client,NULL);
   destroy(instance.host.instance,s,NULL);
   surface_result=VK_ERROR_NATIVE_WINDOW_IN_USE_KHR;
   assert(f->p_vulkan_surface_create(client,&instance,&s)==VK_ERROR_NATIVE_WINDOW_IN_USE_KHR && !s);
   assert(retain_count==released+1);
 }
 assert(present_notes==1000 && destroyed==1000);
 client->funcs->detach(client);client->funcs->detach(client);client->hwnd=NULL;
 surface_result=VK_SUCCESS;
 assert(f->p_vulkan_surface_create(client,&instance,&s)==VK_ERROR_SURFACE_LOST_KHR && !s);
 assert(retain_count==released+1);client_surface_release(client);assert(retain_count==released);
''' + main[main.index(' struct vulkan_physical_device physical='):]
main=main.replace('destroyed==3','destroyed==1003').replace('==STATUS_INVALID_PARAMETER','==(UINT)STATUS_INVALID_PARAMETER')
main=main.replace('f->p_vulkan_surface_create((HWND)0x42,&instance,&s,&client)', 'f->p_vulkan_surface_create(client,&instance,&s)').replace('client=(void *)1;', 'client=NULL;')
assert 'winios_user_driver.pCreateClientSurface = winios_CreateClientSurface;' in driver
assert 'get_unused_client_surface( surface->hwnd, 0, FALSE )' in (wine/'dlls/win32u/vulkan.c').read_text()
run_c('vulkan',pre+'\n#include "'+str(folders/'vulkan_surface_ios.c')+'"\n'+binding+client+main, ['-DWINE_UNIX_LIB','-D__WINESRC__','-DMADEIRA_MOLTENVK=1','-I'+str(wine/'include')])
classes=(folders/'class_ios.c').read_text()
cls_pre=r'''
#include <stdlib.h>
#include <stdio.h>
#include <assert.h>
#include <stdint.h>
#include <pthread.h>
#include <string.h>
#include "wine/list.h"
typedef int BOOL,INT;
typedef void *HINSTANCE,*WNDPROC,*HBRUSH,*HANDLE,*HCURSOR;
typedef uint16_t WCHAR,ATOM;
typedef uint32_t UINT,DWORD,ULONG;
typedef uintptr_t UINT_PTR,ULONG_PTR;
typedef struct { WCHAR *Buffer; UINT Length; } UNICODE_STRING;
typedef struct { UINT cbSize; HINSTANCE hInstance; UINT style; int cbWndExtra; HBRUSH hbrBackground; WNDPROC lpfnWndProc; HCURSOR hCursor; } WNDCLASSEXW;
struct CLASS { struct list entry; UINT_PTR instance; int name_match,local; };
typedef struct CLASS CLASS;
static struct list class_list=LIST_INIT(class_list);
static int locked;
static void user_lock(void) { assert(!locked++); }
static void user_unlock(void) { assert(locked--==1); }
#define get_class_instance(c) ((c)->instance)
#define class_name_matches(c,n) ((c)->name_match)
#define is_local_class(c) ((c)->local)
#define TRACE(...)
#define LOWORD(v) ((uint16_t)(uintptr_t)(v))
#define MAKE_WNDPROC(i) ((WNDPROC)(uintptr_t)(0xffff0000u | LOWORD(i)))
#define MAX_WINPROCS 4096
#define WINPROC_PROC16 ((void *)1)
#define MAKE_FNID(i) (0x8000u | (i))
#define ARRAY_SIZE(a) (sizeof(a)/sizeof(a[0]))
#define ARRAYSIZE(a) ARRAY_SIZE(a)
#define HandleToULong(p) ((DWORD)(uintptr_t)(p))
#define IMAGE_CURSOR 0
#define LR_SHARED 0
#define LR_DEFAULTSIZE 0
#define NtUserInitBuiltinClasses 0
static struct { struct {void *UniqueProcess;} ClientId; void *Peb; int WowTebOffset; } teb;
#define NtCurrentTeb() (&teb)
enum ntuser_client_procs { NTUSER_WNDPROC_MESSAGE, NTUSER_WNDPROC_DESKTOP, NTUSER_WNDPROC_EDIT, NTUSER_WNDPROC_BUTTON, NTUSER_NB_PROCS };
typedef int WINDOWPROC;
static WINDOWPROC winproc_array[MAX_WINPROCS];
static unsigned winproc_used=99;
static ULONG_PTR ios_wow_base(void) {return 0x123400000000ul;}
static unsigned callbacks,seen[5][NTUSER_NB_PROCS],reg_calls;
static HINSTANCE ios_cur_user32_module(void) {return teb.Peb;}
static HCURSOR LoadImageW(void*a,const WCHAR*b,int c,int d,int e,int f){return NULL;}
static void asciiz_to_unicode(WCHAR *out,const char *in){*out=(WCHAR)*in;}
static void RtlInitUnicodeString(UNICODE_STRING *s,WCHAR *p){s->Buffer=p;}
static void NtUserDestroyCursor(HCURSOR c,int flag){assert(0);}
static void KeUserModeCallback(int code,void *p,int n,void **r,ULONG *len){callbacks++;}
static ATOM NtUserRegisterClassExWOW(WNDCLASSEXW *wc,UNICODE_STRING *s,UNICODE_STRING *v,void *m,unsigned fnid,int f,void *o) {
  int pid=(int)(uintptr_t)teb.ClientId.UniqueProcess;
  unsigned proc=fnid&0x7fff;
  assert(fnid&0x8000); assert(proc<NTUSER_NB_PROCS);
  assert(wc->lpfnWndProc==MAKE_WNDPROC(proc) && wc->hInstance==teb.Peb);
  if (proc==NTUSER_WNDPROC_EDIT) assert(wc->cbWndExtra==(teb.WowTebOffset ? 6 : 8));
  reg_calls++;
  if(seen[pid][proc]++)return 0; /* the server rejects duplicates */
  return (ATOM)(0xc000+proc);
}
struct builtin_class_descr {const char *name;UINT style;INT extra;ULONG_PTR cursor;HBRUSH brush;ATOM atom;};
static struct builtin_class_descr builtin_classes[NTUSER_NB_PROCS]={
 [NTUSER_WNDPROC_MESSAGE]={.name="Message"},
 [NTUSER_WNDPROC_DESKTOP]={.name="Desktop"},
 [NTUSER_WNDPROC_EDIT]={.name="Edit",.extra=8},
 [NTUSER_WNDPROC_BUTTON]={.name="Button",.extra=10}
};
'''
cls_main=r'''
int main(void)
{
    unsetenv("MADEIRA_WINPROC_HANDLE");
    unsetenv("MADEIRA_MESSAGE_CLASS");
    assert(get_winproc_ptr(MAKE_WNDPROC(54))==winproc_array+54);
    assert(get_winproc_ptr((WNDPROC)(ios_wow_base()+0xffff0036u))==winproc_array+54);
    assert(!get_winproc_ptr((WNDPROC)(ios_wow_base()+0xfffe0036u)));
    assert(!get_winproc_ptr((WNDPROC)(ios_wow_base()+0x1ffff0036ul)));
    assert(get_winproc_ptr((WNDPROC)(ios_wow_base()+0xfffff036u))==WINPROC_PROC16);
    CLASS a={.instance=0x23345,.local=1,.name_match=1},b={.instance=0x33345,.local=1,.name_match=1};
    list_add_tail(&class_list,&a.entry);
    list_add_tail(&class_list,&b.entry);
    UNICODE_STRING name={0};
    assert(find_class((HINSTANCE)0x3aaaa,&name)==&b && locked);user_unlock();
    assert(!find_class((HINSTANCE)0x4aaaa,&name) && !locked);
    b.local=0;
    assert(find_class((HINSTANCE)0x4aaaa,&name)==&b && locked);user_unlock();
    a.name_match=b.name_match=0;
    b.entry.next=&a.entry;
    assert(!find_class(0,&name) && !locked);
    for(uintptr_t i=1;i<=4;i++) {
      teb.ClientId.UniqueProcess=(void *)i;teb.Peb=(void *)(i+0x900);teb.WowTebOffset=i&1;
      if(i==1) register_desktop_class();
      register_builtin_classes();register_builtin_classes();
      assert(callbacks==i && seen[i][NTUSER_WNDPROC_BUTTON]==1 && seen[i][NTUSER_WNDPROC_EDIT]==1);
      assert(seen[i][NTUSER_WNDPROC_MESSAGE]==(i==1));
      if(i!=1) register_desktop_class();
      assert(seen[i][NTUSER_WNDPROC_DESKTOP]==1 && seen[i][NTUSER_WNDPROC_MESSAGE]==1);
      register_desktop_class(); /* duplicate server response must preserve the session atom */
      assert(builtin_classes[NTUSER_WNDPROC_DESKTOP].atom==0xc001);
      assert(builtin_classes[NTUSER_WNDPROC_MESSAGE].atom==0xc000);
    }
    assert(reg_calls==24);
    puts("PASS: WOW64 winproc rebase, local/global/cyclic class lookup, four pseudo-processes, mixed Edit layouts and retained atoms");
}
'''
cls_body=''.join(section(classes,a) for a in (
    'static WNDPROC ios_winproc_handle_arg(', 'static WINDOWPROC *get_winproc_ptr(',
    'static CLASS *find_class(', 'static void register_builtin(', 'static void register_builtins(',
    'static int ios_message_class_on(', 'void register_builtin_classes(', 'void register_desktop_class('))
run_c('classes',cls_pre+cls_body+cls_main,['-I'+str(wine/'include')])
