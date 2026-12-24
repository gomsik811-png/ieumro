"""화물 종류 성질 flag와 규칙 10개로 혼적 쌍 판정을 만든다.

사용: python3 수성_혼적규칙_생성.py md | list | sql  (판정 표, 금지·확인 목록, SQL 값)
"""
import sys

# code, 이름, 온도(A 상온/C 냉장/F 냉동), 그룹
CATS = [
    ("AMBIENT_FOOD", "상온 식품", "A", "FOOD"),
    ("PRODUCE", "상온 농산물", "A", "FOOD"),
    ("CHILLED_FOOD", "냉장 식품", "C", "FOOD"),
    ("FROZEN_FOOD", "냉동식품", "F", "FOOD"),
    ("SEAFOOD", "수산물", "C", "FOOD"),
    ("GENERAL", "생활용품·잡화", "A", "GOODS"),
    ("APPLIANCE", "가전·전자제품", "A", "FRAGILE"),
    ("FURNITURE", "가구·대형 물품", "A", "FRAGILE"),
    ("MACHINERY", "기계·금속 부품", "A", "HEAVY"),
    ("BUILDING", "건축자재", "A", "DUSTY"),
    ("FEED_FERTILIZER", "비료·사료", "A", "ODOR"),
    ("CHEMICAL", "일반 화학제품", "A", "CHEM"),
    ("HAZARDOUS", "위험물", "A", "HAZ"),
    ("OTHER", "기타", "A", "OTHER"),
]
INFO = {c[0]: c for c in CATS}
RANK = {"ALLOW": 0, "REVIEW": 1, "DENY": 2}


def rules(a, b):
    """적용되는 (판정, 규칙 번호) 목록."""
    _, _, ta, ga = INFO[a]
    _, _, tb, gb = INFO[b]
    gs = {ga, gb}
    out = []
    if "HAZ" in gs:
        out.append(("DENY", "R1"))
    if "OTHER" in gs:
        out.append(("REVIEW", "R2"))
    temps = {ta, tb}
    if "F" in temps and len(temps) > 1:
        out.append(("DENY", "R3"))
    elif temps == {"A", "C"}:
        out.append(("REVIEW", "R4"))
    if "CHEM" in gs and "FOOD" in gs:
        out.append(("DENY", "R5"))
    if "ODOR" in gs and "FOOD" in gs:
        out.append(("DENY", "R6"))
    if (a == "SEAFOOD") != (b == "SEAFOOD"):
        out.append(("REVIEW", "R7"))
    if "DUSTY" in gs and gs & {"FOOD", "FRAGILE"} and a != b:
        out.append(("REVIEW", "R8"))
    if "HEAVY" in gs and "FRAGILE" in gs:
        out.append(("REVIEW", "R9"))
    r10 = {frozenset(p) for p in [("CHEMICAL", "FURNITURE"), ("FEED_FERTILIZER", "GENERAL"),
                                   ("FEED_FERTILIZER", "APPLIANCE"), ("FEED_FERTILIZER", "FURNITURE"),
                                   ("FEED_FERTILIZER", "CHEMICAL")]}
    if frozenset((a, b)) in r10:
        out.append(("REVIEW", "R10"))
    if a == b and ga not in ("HAZ", "OTHER"):
        out = [x for x in out if x[0] == "DENY"]
    return out


def decide(a, b):
    rs = rules(a, b)
    if not rs:
        return "ALLOW", []
    worst = max(rs, key=lambda x: RANK[x[0]])[0]
    return worst, sorted({r for d, r in rs if d == worst})


MARK = {"ALLOW": "○", "REVIEW": "△", "DENY": "✕"}
codes = [c[0] for c in CATS]

if sys.argv[1] == "md":
    head = "| | " + " | ".join(str(i + 1) for i in range(len(codes))) + " |"
    print(head)
    print("|---" * (len(codes) + 1) + "|")
    for i, a in enumerate(codes):
        row = [f"**{i+1}** {INFO[a][1]}"]
        for b in codes:
            row.append(MARK[decide(a, b)[0]])
        print("| " + " | ".join(row) + " |")
    print()
    cnt = {"ALLOW": 0, "REVIEW": 0, "DENY": 0}
    for i, a in enumerate(codes):
        for b in codes[i:]:
            cnt[decide(a, b)[0]] += 1
    print(f"<!-- 쌍 {sum(cnt.values())}개: ALLOW {cnt['ALLOW']}, REVIEW {cnt['REVIEW']}, DENY {cnt['DENY']} -->")
elif sys.argv[1] == "list":
    for i, a in enumerate(codes):
        for b in codes[i:]:
            d, r = decide(a, b)
            if d != "ALLOW":
                print(d, INFO[a][1], "×", INFO[b][1], ",".join(r))
elif sys.argv[1] == "sql":
    rows = []
    for i, a in enumerate(codes):
        for b in codes[i:]:
            x, y = sorted([a, b])
            d, r = decide(a, b)
            rows.append(f"    ('{x}','{y}','CARGO-v1','{d}')" + (f"  -- {','.join(r)}" if r else ""))
    # 주석 뒤 쉼표가 들어가지 않도록 값과 주석을 분리
    body = []
    for k, line in enumerate(rows):
        val, _, cmt = line.partition("  -- ")
        sep = "," if k < len(rows) - 1 else ";"
        body.append(val + sep + (f"  -- {cmt}" if cmt else ""))
    print("\n".join(body))
