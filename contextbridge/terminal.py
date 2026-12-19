"""PowerShell terminal integration helpers and safe command filtering."""
import re

_SECRET = re.compile(r'(?i)(password|passwd|token|secret|api[_-]?key|authorization|bearer|private[_-]?key|client[_-]?secret)\s*[:=]|\bsk-[A-Za-z0-9_-]{12,}|-----BEGIN .*PRIVATE KEY-----')


def safe_command(command: str) -> bool:
    command = (command or '').strip()
    if not command or len(command) > 1200 or _SECRET.search(command):
        return False
    # Avoid recording commands likely to expose credential material or bulk file contents.
    blocked = (' set-content ', ' add-content ', ' out-file ', ' type ', ' get-content ')
    padded = ' ' + command.lower() + ' '
    return not any(x in padded for x in blocked)
