from . import sheet_qx_font as f
from .saved_qx_growth import require
class MappingParser(f.FontParser):
    def __init__(self, data):
        super().__init__(data)
        self.member_spans = {}
    def obj(self, oid, name, names, types):
        obj = {'_id': oid, '_class': name}
        self.ob[oid] = obj
        for n, (t, x) in zip(names, types):
            start = self.p
            self.stack.append((name,n,start))
            obj[n] = self.prim(x) if t == 0 else self.rec()
            self.stack.pop()
            self.member_spans[oid,n] = (start,self.p,t,x)
            if t == 0 and x in (6,8,11):
                self.fields[oid,n] = (start,self.p,x)
        return obj


def category_parts(old, slot):
    # Keep the original round heading, line separators and all following text.
    m=f.b49.TITLE.match(old)
    require(m is not None and f'R{m[1]}Q{m[2]}'==slot, f'{slot}: invalid category heading')
    tail=old[m.end():]
    lines=tail.splitlines(keepends=True)
    require(bool(lines),f'{slot}: missing category line')
    first=lines[0]; category=first.rstrip('\r\n')
    require(bool(category.strip()),f'{slot}: blank category line')
    return old[:m.end()],category,first[len(category):]+''.join(lines[1:])
