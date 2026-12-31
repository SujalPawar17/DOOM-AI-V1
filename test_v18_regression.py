import sys
sys.path.insert(0, r'C:\Users\dell\Desktop\DOOM')

# V16 tests
import core.v16.models
from core.v16.models import MemoryRecord, HybridRankingWeights, DEFAULT_HYBRID_WEIGHTS, V16_HYBRID_WEIGHTS
mr = MemoryRecord(memory_id='m1', owner_id='o1', memory_type='SEMANTIC', title='test', content='content')
d = mr.to_dict()
mr2 = MemoryRecord.from_dict(d)
v5 = mr.to_v5_record()
print('V16: import, to_dict, from_dict, to_v5_record all OK')

# V17 models
from core.v17.models import DecisionRecord, ReasoningMode
print('V17 models import OK')

# V17 reasoning all modes
from core.v17.reasoning import V17ReasoningEngine
engine = V17ReasoningEngine(owner_id='test_owner')
for mode in ['FAST', 'STANDARD', 'DEEP']:
    result = engine.reason('test request', reasoning_mode=mode)
    print('V17 %s: mode=%s, alternatives=%d' % (mode, result.get('mode'), len(result.get('alternatives', []))))

print('All regression tests PASSED')
