"""Safe permission clamping for extracted files and directories.

Archive entries and uploaded bundles carry their own mode bits. Honouring
them verbatim lets a crafted archive create setuid binaries or group/world
writable files, so every mode is clamped to a conservative base before it is
applied.
"""

import stat


def clamp_mode(mode: int, is_dir: bool = False, is_executable: bool = False) -> int:
    """Clamp a file or directory mode to safe values.

    Files are capped at ``0o644`` (plus executable bits when requested),
    directories at ``0o755``. Setuid/setgid/sticky bits and group/world write
    permissions are always removed. Directories also get the minimum
    read/execute bits restored so extracted trees stay traversable.
    """
    mode &= ~(stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX)
    mode &= ~(stat.S_IWGRP | stat.S_IWOTH)

    if is_dir:
        return (mode & 0o755) | 0o755

    base_mode = 0o644 | (0o111 if is_executable else 0)
    return mode & base_mode


def clamp_archive_mode(mode: int, is_dir: bool = False) -> int:
    """Clamp a mode taken from an archive entry, preserving executable bits."""
    return clamp_mode(
        mode,
        is_dir=is_dir,
        is_executable=bool(mode & 0o111),
    )
