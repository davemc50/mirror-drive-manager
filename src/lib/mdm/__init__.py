"""Mirror Drive Manager engine: reads and drives md, LVM and disks on a DSM NAS."""
import os
_v = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'VERSION')
__version__ = open(_v).read().strip() if os.path.exists(_v) else 'dev'
