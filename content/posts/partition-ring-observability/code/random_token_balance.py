import random, bisect
def shares(n, per, seed):
    r = random.Random(seed)
    pts = sorted((r.randrange(2**32), i) for i in range(n) for _ in range(per))
    own = [0]*n
    prev = pts[-1][0]-2**32
    for t, i in pts:
        own[i] += t-prev; prev = t
    return [100*o/2**32 for o in own]
for n in (4,16,50):
    for per in (128,512):
        lo=[];hi=[]
        for s in range(20):
            sh = shares(n, per, s); lo.append(min(sh)); hi.append(max(sh))
        print(n, per, "fair %.3f"%(100/n), "over 20 seeds: min share avg %.3f worst %.3f; max share avg %.3f worst %.3f"%(sum(lo)/20, min(lo), sum(hi)/20, max(hi)))
