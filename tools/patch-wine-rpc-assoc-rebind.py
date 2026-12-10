#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Wine rpcrt4: rebind with assoc_group_id = 0 when a restarted server rejects a stale assoc_gid (build 1006).

Mafia II CEG (BQZ7HY, CMAKBY, WENFE9): after Dock restarts services.exe, rpcrt4's client RpcAssoc
still holds the dead server's non-zero assoc_group_id. The restarted services.exe rejects the
bind with RPC_S_NO_CONTEXT_AVAILABLE (1765) -> PKT_BIND_NACK -> RPC_S_CALL_FAILED_DNE (1727).
Additionally, upstream rpc_assoc.c sets NewConnection->assoc before Increment(&assoc->connection_cnt),
so releasing a failed connection decrements connection_cnt below 0 and prevents assoc_group_id from
ever resetting.

Fix in dlls/rpcrt4/rpc_assoc.c (RpcAssoc_GetClientConnection):
  - Clear NewConnection->assoc before releasing a connection that failed before connection_cnt++.
  - When RpcAssoc_BindConnection fails with RPC_S_CALL_FAILED_DNE while assoc->assoc_group_id != 0,
    reset assoc->assoc_group_id = 0 and retry bind once on a fresh connection.

Keyless, zero impact on successful binds. Idempotent; fails by name when an anchor moved.
Usage: patch-wine-rpc-assoc-rebind.py WINE-DIR
"""
from pathlib import Path
import sys

MARKER = "madeira-bcd: rpc-assoc-rebind"
FILE = "dlls/rpcrt4/rpc_assoc.c"

OLD = """    NewConnection->assoc = assoc;
    status = RPCRT4_OpenClientConnection(NewConnection);
    if (status != RPC_S_OK)
    {
        RPCRT4_ReleaseConnection(NewConnection);
        return status;
    }

    status = RpcAssoc_BindConnection(assoc, NewConnection, InterfaceId, TransferSyntax);
    if (status != RPC_S_OK)
    {
        RPCRT4_ReleaseConnection(NewConnection);
        return status;
    }

    InterlockedIncrement(&assoc->connection_cnt);
"""

NEW = """    /* """ + MARKER + """ (build 1006, Mafia II CEG BQZ7HY/CMAKBY/WENFE9): do not bind
     * NewConnection->assoc until connection_cnt is incremented, and retry once with
     * assoc_group_id = 0 if a restarted server rejects a stale assoc_group_id (1727). */
    for (;;)
    {
        BOOL stale_retry = FALSE;

        status = RPCRT4_OpenClientConnection(NewConnection);
        if (status != RPC_S_OK)
        {
            RPCRT4_ReleaseConnection(NewConnection);
            return status;
        }

        status = RpcAssoc_BindConnection(assoc, NewConnection, InterfaceId, TransferSyntax);
        if (status == RPC_S_OK)
            break;

        EnterCriticalSection(&assoc->cs);
        if (status == RPC_S_CALL_FAILED_DNE && assoc->assoc_group_id != 0)
        {
            assoc->assoc_group_id = 0;
            stale_retry = TRUE;
        }
        LeaveCriticalSection(&assoc->cs);

        RPCRT4_ReleaseConnection(NewConnection);
        if (!stale_retry)
            return status;

        TRACE("retrying bind for assoc %p with cleared assoc_group_id\\n", assoc);
        status = RPCRT4_CreateConnection(&NewConnection, FALSE,
            assoc->Protseq, assoc->NetworkAddr,
            assoc->Endpoint, assoc->NetworkOptions,
            AuthInfo, QOS, CookieAuth);
        if (status != RPC_S_OK)
            return status;
    }

    NewConnection->assoc = assoc;
    InterlockedIncrement(&assoc->connection_cnt);
"""


def patch(src):
    if MARKER in src:
        if src.count(NEW) != 1:
            raise ValueError("partial or changed rpc-assoc-rebind patch")
        return src
    if src.count(OLD) != 1:
        raise ValueError("RpcAssoc_GetClientConnection bind block not found once in rpc_assoc.c (Wine changed)")
    return src.replace(OLD, NEW, 1)


def main():
    if len(sys.argv) != 2:
        sys.exit("Usage: patch-wine-rpc-assoc-rebind.py WINE-DIR")
    path = Path(sys.argv[1]) / FILE
    if not path.is_file():
        sys.exit(f"patch-wine-rpc-assoc-rebind: {path} not found")
    source = path.read_text()
    try:
        result = patch(source)
    except ValueError as err:
        sys.exit(f"patch-wine-rpc-assoc-rebind: {err}")
    if result == source:
        print("patch-wine-rpc-assoc-rebind: already in")
    else:
        path.write_text(result)
        print("patch-wine-rpc-assoc-rebind: patched")


if __name__ == "__main__":
    main()
