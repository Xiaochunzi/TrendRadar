"""Convert an existing verified checkpoint without changing tensor values."""
import os
from pathlib import Path

import torch

root = Path(os.environ.get('DLS_DATA_DIR', 'data')) / 'models' / 'asr'
for checkpoint in root.glob('*/model.pt'):
    target = checkpoint.with_name('model.mmap.pt')
    if target.exists():
        continue
    state = torch.load(checkpoint, map_location='cpu', weights_only=True)
    temporary = target.with_suffix('.pt.tmp')
    torch.save(state, temporary)
    temporary.replace(target)
    print(f'Converted {checkpoint.parent.name}')
