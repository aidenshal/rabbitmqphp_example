"""Read source and unit files only. Do not import or run deployment code."""
import ast
import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent


def source(file):
    return ast.parse((HERE/file).read_text())


def assignment(tree, name):
    return next(n.value for n in tree.body if isinstance(n,ast.Assign)
                and isinstance(n.targets[0],ast.Name) and n.targets[0].id == name)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


role = source('handoff.py')
stage = source('stage.py')
php = ast.literal_eval(assignment(role,'PHP_FILES'))
for file, expected in php.items():
    directory = HERE.parent/'worker' if file == 'live_worker.php' else HERE.parents[2]
    assert digest(directory/file) == expected, file

# Compare the existing S2 unit pins, the S2 reverse monitor and the separate S3 unit.
pins = assignment(role,'DEFINITIONS')
units = assignment(source('../worker/update_probe.py'),'UNITS')
assert [key.id for key in pins.keys] == ['S2','S3']
assert {v.value for v in units.values} == {v.value for v in pins.values[0].values[:2]}
for name, value in zip(pins.values[0].keys[2:], pins.values[0].values[2:]):
    assert digest(HERE/name.value) == value.value
path = HERE/'applyweek-quorum-worker.service'
assert digest(path) == pins.values[1].values[0].value
lines = path.read_text().splitlines()
assert '[Install]' not in lines and 'SupplementaryGroups=applyweek-receiver' in lines
assert 'ConditionPathIsMountPoint=/var/lib/applyweek-receiver/vault' in lines
assert 'BindsTo=applyweek-receiver.service' in lines
for gate in ['/run/applyweek-ha/permit.json','/etc/applyweek-quorum-worker/authorized',
             '/var/lib/applyweek-handoff/release.json']:
    assert 'ConditionPathExists='+gate in lines
for setting, name in [('worker.json','worker.json'),('database.ini','writer.ini')]:
    assert f'LoadCredential={setting}:/var/lib/applyweek-receiver/vault/standby/{name}' in lines
assert '/home/' not in path.read_text() and 'read.ini' not in path.read_text()

# The staging script is not an election manager and has no worker start commands.
commands = {n.args[0].value for n in ast.walk(stage) if isinstance(n,ast.Call)
            and isinstance(n.func,ast.Attribute) and n.func.attr=='ctl'}
assert commands == {'is-active','daemon-reload'}
for name, stop in [('ready','return '), ('fence','inhibit(')]:
    block = ast.unparse(next(n for n in role.body if isinstance(n,ast.FunctionDef) and n.name==name))
    assert block.index('staged(') < block.index(stop)
    assert block.index('enrollment(') < block.index(stop)
print('PASS static source, pinned file and systemd gate checks. No role code executed.')
