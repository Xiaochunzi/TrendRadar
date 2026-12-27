"""Run with the project's venv after installing FunASR 1.4.16."""
import importlib.util
from pathlib import Path

spec = importlib.util.find_spec('funasr')
if spec is None or spec.origin is None:
    raise SystemExit('Install FunASR first.')
path = Path(spec.origin).parent / 'train_utils' / 'load_pretrained_model.py'
source = path.read_text()
if 'model.mmap.pt' not in source:
    replacements = {
        'ori_state = torch.load(path, map_location=map_location)':
            'from pathlib import Path\n        mapped = Path(path).with_name("model.mmap.pt")\n'
            '        ori_state = torch.load(str(mapped) if mapped.exists() else path, '
            'map_location=map_location, mmap=mapped.exists())',
        'src_state = copy.deepcopy(ori_state)': 'src_state = ori_state',
        'obj.load_state_dict(dst_state, strict=True)':
            'obj.load_state_dict(dst_state, strict=True, assign=True)',
    }
    for before, after in replacements.items():
        if before not in source:
            raise SystemExit('Unsupported FunASR loader; no changes written.')
        source = source.replace(before, after)
    backup = path.with_suffix('.py.before-low-memory')
    if not backup.exists():
        backup.write_text(path.read_text())
    # Replace the inode so other environments sharing the package cache stay unchanged.
    temporary = path.with_suffix('.py.tmp')
    temporary.write_text(source)
    temporary.replace(path)
print('FunASR low-memory loader is ready.')
