"""Build a portable CLI tar archive without local ownership or extended attributes."""

import sys
import tarfile


def portable(entry):
    entry.uid = entry.gid = 0
    entry.uname = entry.gname = ""
    entry.pax_headers = {}
    entry.mtime = 0
    return entry


with tarfile.open(sys.argv[2], "w:gz", format=tarfile.USTAR_FORMAT) as archive:
    archive.add(sys.argv[1], arcname="subtitler-cli", filter=portable)
