// 1. 멀티홉: 산성 키틴(재료)으로 만든 물건 가운데 바뀐 것과, 그 PR이 든 이유
MATCH (m:Entity {uid:'material:acidchitin'})<-[:MADE_OF]-(e)<-[:ON]-(c:Change {cosmetic:false, inherited:false})<-[:HAS_CHANGE]-(cs)
OPTIONAL MATCH (cs)-[:JUSTIFIED_BY]->(r)
RETURN cs.pr AS pr, e.id AS entity, c.path AS path, c.old AS old, c.new AS new, collect(DISTINCT r.kind) AS reasons
ORDER BY pr, entity LIMIT 12;

// 2. 시간: 같은 속성이 여러 PR에서 바뀐 엔티티(값의 이력)
MATCH (cs:ChangeSet)-[:HAS_CHANGE]->(c:Change {cosmetic:false, inherited:false})-[:ON]->(e:Entity)
WHERE c.path <> ''
WITH e, c.path AS path, c ORDER BY c.valid_from
WITH e, path, collect({pr: c.uid, at: toString(date(c.valid_from)), old: c.old, new: c.new}) AS hist
WHERE size(hist) >= 3
RETURN e.uid AS entity, path, size(hist) AS n, [h IN hist | h.at + ' ' + coalesce(toString(h.old),'∅') + '→' + coalesce(toString(h.new),'∅')] AS history
ORDER BY n DESC LIMIT 8;

// 3. 멀티홉: 몬스터가 떨어뜨리는 아이템 그룹(2단계까지) 안의 아이템이 바뀐 경우
MATCH (mon:Entity {type:'MONSTER'})-[:DROPS]->(:Entity)-[:CONTAINS*0..2]->(it:Entity {type:'ITEM'})<-[:ON]-(c:Change {cosmetic:false, inherited:false})<-[:HAS_CHANGE]-(cs)
RETURN mon.id AS monster, it.id AS item, c.path AS path, cs.pr AS pr LIMIT 10;

// 4. 상속: 부모 한 번의 변경이 copy-from으로 몇 개의 자식에게 번졌나
MATCH (cs:ChangeSet)-[:HAS_CHANGE]->(c:Change {inherited:true})-[:INHERITED_FROM]->(p:Entity)
RETURN cs.pr AS pr, p.uid AS parent, count(DISTINCT c) AS inherited_changes ORDER BY inherited_changes DESC LIMIT 8;

// 5. 토론이 짚은 엔티티(MENTIONS)와 실제 바뀐 엔티티(ON)의 겹침
MATCH (cs:ChangeSet)
OPTIONAL MATCH (cs)-[:HAS_CHANGE]->(c:Change {cosmetic:false, inherited:false})-[:ON]->(e)
WITH cs, collect(DISTINCT e) AS changed
OPTIONAL MATCH (cs)-[:MENTIONS]->(m)
WITH cs, changed, collect(DISTINCT m) AS mentioned
RETURN sum(size(changed)) AS changed_entities, sum(size(mentioned)) AS mentioned_entities,
       sum(size([x IN mentioned WHERE x IN changed])) AS both;

// 6. 시간: master 머지와 릴리스 포함은 다르다. PR을 릴리스 소속으로 나눈다(3장)
MATCH (cs:ChangeSet)
RETURN cs.release AS release, count(*) AS prs,
       toString(date(min(cs.merged_at))) AS first, toString(date(max(cs.merged_at))) AS last ORDER BY release;

// 7. 시간: 그 날짜 기준 값(as-of). 무게가 두 번 이상 바뀐 아이템 하나를 세 날짜로 본다
MATCH (c:Change {path:'weight', inherited:false, cosmetic:false})-[:ON]->(e:Entity)
WITH e, c ORDER BY c.valid_from
WITH e, collect(c) AS cs WHERE size(cs) >= 2
WITH e, cs LIMIT 1
UNWIND ['2024-06-01', '2025-06-01', '2026-06-01'] AS d
WITH e, cs, d, [x IN cs WHERE x.valid_from <= datetime(d)] AS done
RETURN e.uid AS entity, d AS as_of, CASE WHEN size(done) = 0 THEN cs[0].old ELSE done[-1].new END AS weight;

// 8. 시간+멀티홉: 0.I 릴리스에 들어가지 않은(master에만 있는) 무게·부피 변경과 그 이유
MATCH (cs:ChangeSet)-[:HAS_CHANGE]->(c:Change {cosmetic:false, inherited:false})-[:ON]->(e:Entity {type:'ITEM'})
WHERE c.attr IN ['weight', 'volume'] AND NOT EXISTS { (cs)-[:RELEASED_IN]->(:Version {tag:'0.I'}) }
OPTIONAL MATCH (cs)-[:JUSTIFIED_BY]->(r)
RETURN cs.pr AS pr, cs.title AS title, count(DISTINCT e) AS items, collect(DISTINCT r.kind)[..3] AS reasons
ORDER BY items DESC LIMIT 5;
