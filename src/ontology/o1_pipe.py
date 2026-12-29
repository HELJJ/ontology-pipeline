"""Local operator RPC. The token comes from the kernel, never from JSON."""

import json
import struct
from contextlib import contextmanager

from .o3 import require


@contextmanager
def managed(h):
    try:
        yield h
    finally:
        h.Close()


PIPE = r"\\.\pipe\OntologyPipeline-O1-v2"
MAX = 65536


def peer(pipe):
    import win32api
    import win32security as sec

    sec.ImpersonateNamedPipeClient(pipe)
    try:
        with managed(
            sec.OpenThreadToken(win32api.GetCurrentThread(), 8, True)
        ) as token:
            groups = {
                sec.ConvertSidToStringSid(s)
                for s, _ in sec.GetTokenInformation(token, sec.TokenGroups)
            }
            return sec.ConvertSidToStringSid(
                sec.GetTokenInformation(token, sec.TokenUser)[0]
            ), "S-1-5-32-544" in groups
    finally:
        sec.RevertToSelf()


def listener(service, clients):
    import pywintypes
    import win32pipe as wp
    import win32security as sec

    # FILE_READ_DATA | FILE_WRITE_DATA | READ_CONTROL | SYNCHRONIZE, never CREATE_PIPE_INSTANCE.
    acl = sec.ACL()
    for sid in set(clients):
        acl.AddAccessAllowedAce(2, 0x120003, sec.ConvertStringSidToSid(sid))
    owner = sec.ConvertStringSidToSid(service)
    acl.AddAccessAllowedAce(2, 0x1F01FF, owner)
    sd = sec.SECURITY_DESCRIPTOR()
    sd.SetSecurityDescriptorOwner(owner, False)
    sd.SetSecurityDescriptorDacl(True, acl, False)
    sa = pywintypes.SECURITY_ATTRIBUTES()
    sa.SECURITY_DESCRIPTOR = sd
    return managed(
        wp.CreateNamedPipe(
            PIPE,
            wp.PIPE_ACCESS_DUPLEX | 0x80000,
            wp.PIPE_TYPE_MESSAGE | wp.PIPE_READMODE_MESSAGE | 8,
            1,
            MAX,
            MAX,
            5000,
            sa,
        )
    )


def request(args, service):
    import win32file as wf
    import win32security as sec

    # SECURITY_SQOS_PRESENT and SECURITY_IDENTIFICATION prohibit delegated actions.
    with managed(wf.CreateFile(PIPE, 0x120003, 0, None, 3, 0x110000, None)) as pipe:
        sd = sec.GetSecurityInfo(
            pipe, sec.SE_KERNEL_OBJECT, sec.OWNER_SECURITY_INFORMATION
        )
        require(
            sec.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner()) == service,
            "wrong O1 service",
        )
        payload = json.dumps(args, ensure_ascii=False).encode()
        require(len(payload) < MAX, "oversized command")
        wf.WriteFile(pipe, payload)
        chunks = []
        _, header = wf.ReadFile(pipe, 4)
        size = struct.unpack(">I", header)[0]
        while size:
            _, part = wf.ReadFile(pipe, min(MAX, size))
            require(part, "truncated RPC")
            chunks.append(part)
            size -= len(part)
        response = json.loads(b"".join(chunks))
        require(response["ok"], response["result"])
        return response["result"]


def serve(pipe, dispatch, *, once=False):
    import pywintypes
    import win32file as wf
    import win32pipe as wp

    while True:
        try:
            try:
                wp.ConnectNamedPipe(pipe, None)
            except pywintypes.error as exc:
                if exc.winerror != 535:
                    raise
            try:
                status, payload = wf.ReadFile(pipe, MAX)
                require(status == 0 and len(payload) < MAX, "invalid message")
                actor, privileged = peer(pipe)
                result = dispatch(json.loads(payload), actor, privileged)
                response = {"ok": True, "result": result}
            except Exception as exc:  # noqa: BLE001 - reject one RPC without exposing private details
                response = {"ok": False, "result": "O1 refused: " + type(exc).__name__}
            raw = json.dumps(response, ensure_ascii=False).encode()
            wf.WriteFile(pipe, struct.pack(">I", len(raw)))
            for n in range(0, len(raw), MAX):
                wf.WriteFile(pipe, raw[n : n + MAX])
            wf.FlushFileBuffers(pipe)
        except pywintypes.error as exc:
            if exc.winerror not in (109, 232, 233):
                raise
        finally:
            wp.DisconnectNamedPipe(pipe)
        if once:
            return
