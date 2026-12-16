"""Independent uniform permutation of answer choices; preserve correct answer identity."""
from secrets import SystemRandom
from copy import deepcopy

EXCLUDED={'R3Q2','R3Q4','R4Q2','R4Q5','R4Q6'}

def shuffle_rows(rows, rng=None):
    rng=SystemRandom() if rng is None else rng
    output=deepcopy(rows)
    for r in output:
        slot=r.get('slot','');n=6 if slot.startswith('R4') else 4
        a=r.get('answers');i=r.get('correct_index')
        if slot in EXCLUDED or r.get('special') or not isinstance(a,list) or len(a)!=6 or type(i) is not int or not 0<=i<n:continue
        if any(not isinstance(v,str) or not v.strip() for v in a[:n]) or len({v.strip().casefold() for v in a[:n]})!=n:continue
        order=list(range(n));rng.shuffle(order)
        r['answers']=[a[j] for j in order]+a[n:]
        r['correct_index']=order.index(i);r['correct']=a[i]
    return output
