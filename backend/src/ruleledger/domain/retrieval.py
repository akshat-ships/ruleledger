"""Deterministic reciprocal-rank fusion over already eligible evidence."""


def fuse_rankings(*rankings,limit=6,k=60):
    if type(limit) is not int or not 1<=limit<=10 or type(k) is not int or k<1:
        raise ValueError('Invalid fusion settings')
    scores,records={},{}
    for ranking in rankings:
        seen=set()
        for rank,hit in enumerate(ranking,1):
            key=hit['version_id']
            if key in seen:
                continue
            seen.add(key)
            records.setdefault(key,hit)
            scores[key]=scores.get(key,0)+1/(k+rank)
    keys=sorted(scores,key=lambda key:(-scores[key],key))[:limit]
    return [{**records[key],'fusion_score':scores[key]} for key in keys]
