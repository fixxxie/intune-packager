import os
import re
import shutil
import subprocess
from pathlib import Path


def sanitize(s: str) -> str:
    """Strip characters unsafe for filenames; collapse spaces to nothing."""
    return re.sub(r'[^\w.]', '', s.replace(' ', ''))


def build_filename(pkg_id: int, publisher: str, app_name: str, version: str, arch: str) -> str:
    parts = [
        f"{pkg_id:06d}",
        sanitize(publisher),
        sanitize(app_name),
        sanitize(version),
        arch.lower(),
    ]
    return '_'.join(p for p in parts if p) + '.intunewin'


def run_packaging(tool_path: str, source_dir: str, setup_file: str, output_dir: str) -> str:
    """
    Run IntuneWinAppUtil.exe and return the path to the generated .intunewin file.
    setup_file may be an absolute path or a name relative to source_dir.
    """
    if not os.path.exists(tool_path):
        raise FileNotFoundError(f"IntuneWinAppUtil.exe not found: {tool_path}")

    os.makedirs(output_dir, exist_ok=True)

    # IntuneWinAppUtil expects just the filename for -s, not a full path
    setup_name = Path(setup_file).name

    cmd = [tool_path, '-c', source_dir, '-s', setup_name, '-o', output_dir, '-q']
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)

    if result.returncode != 0:
        raise RuntimeError(
            f"IntuneWinAppUtil failed (exit {result.returncode}):\n"
            f"{result.stderr or result.stdout}"
        )

    # Tool outputs <setup_stem>.intunewin
    expected = Path(output_dir) / f"{Path(setup_name).stem}.intunewin"
    if expected.exists():
        return str(expected)

    matches = sorted(Path(output_dir).glob('*.intunewin'), key=os.path.getmtime, reverse=True)
    if not matches:
        raise FileNotFoundError("IntuneWinAppUtil ran but produced no .intunewin file")
    return str(matches[0])


def rename_to_convention(raw_path: str, target_name: str) -> str:
    """Rename the generated .intunewin file to follow the naming convention."""
    target = Path(raw_path).parent / target_name
    if str(raw_path) != str(target):
        if target.exists():
            target.unlink()
        shutil.move(raw_path, target)
    return str(target)
