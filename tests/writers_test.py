"""Exercise the actual writer loop against temporary files and mocked services."""
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess

source = (Path(__file__).resolve().parents[1] / 'deploy/hosts/broker.sh').read_text()
body = source.split('# Override the entry point')[1].split('\n', 1)[1].split('systemctl enable')[0]
with TemporaryDirectory() as folder:
    script = """
set -euo pipefail
sleep() { :; }
systemctl() {
    if [[ $1 == show ]]; then cat "$2.d/50-applyweek.conf"; fi
}
""" + body.replace('/etc/systemd/system/', '')
    subprocess.run(['bash', '-c', script], cwd=folder, check=True)
    for env in ['dev', 'qa', 'prod']:
        file = Path(folder) / f'applyweek-{env}-logwriter.service.d/50-applyweek.conf'
        if not file.read_text().endswith(f'/logging/{env}_log_writer.py\n'):
            raise RuntimeError('Wrong writer for ' + env)
print("PASS separate Dev, QA and Production writer entry points")
