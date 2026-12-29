"""Windows workbench boundary. Fail closed outside NTFS ACL/handle support."""

import ctypes
import json
import os
import subprocess
import tempfile
from pathlib import Path

from .o3 import require

AUTHORITY = Path("C:/ProgramData/OntologyPipeline/O1/authority.json")


def _acl(path, mode):
    require(
        os.name == "nt" and path.is_absolute() and path.resolve() == path,
        "Windows local path required",
    )
    for p in (path, *path.parents):
        require(not p.lstat().st_file_attributes & 0x400, "reparse point")
    script = r"""
$ErrorActionPreference='Stop'
$p=$env:O1_PATH
$me=[Security.Principal.WindowsIdentity]::GetCurrent().User
$trusted=@('S-1-5-18','S-1-5-32-544')
if ($env:O1_MODE -ne 'authority') {$trusted+=$me.Value}
$acl=Get-Acl -LiteralPath $p
if ($env:O1_MODE -eq 'seal') {
  $acl.SetAccessRuleProtection($true,$false)
  foreach ($r in @($acl.Access)) { $acl.RemoveAccessRuleAll($r) }
  $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($me,'ReadAndExecute','Allow'))
  Set-Acl -LiteralPath $p -AclObject $acl
  $acl=Get-Acl -LiteralPath $p
}
if ($trusted -notcontains $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value) {throw 'unsafe owner'}
foreach ($r in $acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])) {
  if ($r.AccessControlType -ne 'Allow') { continue }
  if ($env:O1_MODE -eq 'authority' -and !($r.FileSystemRights -band 0xd0156)) {continue}
  if ($trusted -notcontains $r.IdentityReference.Value) {throw 'non-private ACL'}
  if ($env:O1_MODE -eq 'seal' -and ($r.FileSystemRights -band 0xd0156)) {throw 'writable snapshot'}
}
$me.Value
"""
    return subprocess.check_output(
        [
            r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            script,
        ],
        env=dict(
            os.environ,
            PSModulePath=r"C:\Windows\System32\WindowsPowerShell\v1.0\Modules",
            O1_PATH=str(path),
            O1_MODE=mode,
        ),
        text=True,
    ).strip()


def _read(path):
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    with path.open("rb") as f:
        handle = wintypes.HANDLE(msvcrt.get_osfhandle(f.fileno()))

        def identity():
            buf = ctypes.create_unicode_buffer(32768)
            size = kernel.GetFinalPathNameByHandleW(handle, buf, len(buf), 0)
            require(
                0 < size < len(buf) and Path(buf.value.removeprefix("\\\\?\\")) == path,
                "redirected file",
            )
            st = os.fstat(f.fileno())
            require(
                st.st_nlink == 1
                and st.st_ino
                and os.path.samestat(st, path.stat(follow_symlinks=False)),
                "linked evidence",
            )
            return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns

        before = identity()
        data = f.read()
        require(before == identity(), "changed file")
        return data


def authority():
    _acl(AUTHORITY.parent, "authority")
    sid = _acl(AUTHORITY, "authority")
    data = json.loads(_read(AUTHORITY))
    return sid, data


def role_check(data, role, source, actor):
    roles = data["sources"][source]
    groups = [
        set(roles.get(k, []))
        for k in (
            "activate",
            "transition",
            "decide",
            "publish",
            "restore",
            "sample",
            "inherit",
            "resolve",
        )
    ]
    require(
        all(not (a & b) for i, a in enumerate(groups) for b in groups[i + 1 :]),
        "overlapping duties",
    )
    require(
        actor != data["service_sid"] and actor in roles[role], "unauthorized operator"
    )


def authorize(role, root, source, actor):
    sid, data = authority()
    require(
        data["root"] == str(root) and sid == data["service_sid"], "service identity"
    )
    role_check(data, role, source, actor)
    if role == "restore":
        for enrolled in data["sources"]:
            role_check(data, role, enrolled, actor)
    from src.storage.o1_journal import paths

    for p in (
        root.parent,
        root,
        root / "docs",
        root.parent / "backups",
        root / "operations",
        root / "operations/workbench.sqlite",
        *paths(root.parent),
    ):
        _acl(p, "private")
    return actor


def stage(root, sid, files, recheck):
    _acl(root, "private")
    target = root / sid
    require(not target.exists(), "immutable snapshot")
    folder = Path(tempfile.mkdtemp(dir=root, prefix=".staging-"))
    for name, data in files.items():
        path = folder / name
        require(path.parent == folder, "unexpected file path")
        with path.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        _acl(path, "seal")
        require(_read(path) == data, "staging drift")
    _acl(folder, "seal")
    recheck()
    require({p.name: _read(p) for p in folder.iterdir()} == files, "snapshot drift")
    folder.rename(target)
    return target
