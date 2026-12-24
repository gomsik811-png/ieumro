-- 화물 종류를 이수성 초안의 14개로 바꾸고 혼적 규칙 CARGO-v1을 넣는다(이슈 #32).
ALTER TABLE freight.cargo_categories ADD COLUMN IF NOT EXISTS group_name text CHECK (btrim(group_name) <> '');
COMMENT ON COLUMN freight.cargo_categories.group_name IS '등록 화면에서 종류를 묶어 보여 주는 이름';
INSERT INTO freight.cargo_categories(code,name,group_name,default_mixing,sort_order) VALUES
    ('AMBIENT_FOOD','상온 식품','식품','REVIEW',10),
    ('PRODUCE','상온 농산물','식품','REVIEW',20),
    ('CHILLED_FOOD','냉장 식품','식품','REVIEW',30),
    ('FROZEN_FOOD','냉동식품','식품','REVIEW',40),
    ('SEAFOOD','수산물','식품','REVIEW',50),
    ('GENERAL','생활용품·잡화','공산품','REVIEW',60),
    ('APPLIANCE','가전·전자제품','공산품','REVIEW',70),
    ('FURNITURE','가구·대형 물품','공산품','REVIEW',80),
    ('MACHINERY','기계·금속 부품','산업·자재','REVIEW',90),
    ('BUILDING','건축자재','산업·자재','REVIEW',100),
    ('FEED_FERTILIZER','비료·사료','산업·자재','REVIEW',110),
    ('CHEMICAL','일반 화학제품','주의 화물','REVIEW',120),
    ('HAZARDOUS','위험물','주의 화물','DENY',130),
    ('OTHER','기타','주의 화물','REVIEW',140)
ON CONFLICT (code) DO UPDATE SET (name,group_name,default_mixing,sort_order)
    = (EXCLUDED.name,EXCLUDED.group_name,EXCLUDED.default_mixing,EXCLUDED.sort_order);

-- 0010의 임시 종류 4개. 이미 화물에 쓴 코드는 지울 수 없으므로 새 요청에서만 숨긴다.
UPDATE freight.cargo_categories SET active=false
 WHERE code IN ('FRESH_PRODUCE','PROCESSED_FOOD','HOUSEHOLD','LIQUID');
DELETE FROM freight.cargo_categories c
 WHERE code IN ('FRESH_PRODUCE','PROCESSED_FOOD','HOUSEHOLD','LIQUID')
   AND NOT EXISTS (SELECT FROM freight.cargo_items i WHERE i.category_code=c.code);

-- 같은 종류끼리를 포함한 105쌍. 주석은 판정을 정한 규칙 번호이며 docs/협업/수성_화물종류_혼적규칙_초안.md 3장을 따른다.
INSERT INTO freight.cargo_compatibility(cargo_category_a,cargo_category_b,rule_version,decision) VALUES
    ('AMBIENT_FOOD','AMBIENT_FOOD','CARGO-v1','ALLOW'),
    ('AMBIENT_FOOD','PRODUCE','CARGO-v1','ALLOW'),
    ('AMBIENT_FOOD','CHILLED_FOOD','CARGO-v1','REVIEW'),  -- R4
    ('AMBIENT_FOOD','FROZEN_FOOD','CARGO-v1','DENY'),  -- R3
    ('AMBIENT_FOOD','SEAFOOD','CARGO-v1','REVIEW'),  -- R4,R7
    ('AMBIENT_FOOD','GENERAL','CARGO-v1','ALLOW'),
    ('AMBIENT_FOOD','APPLIANCE','CARGO-v1','ALLOW'),
    ('AMBIENT_FOOD','FURNITURE','CARGO-v1','ALLOW'),
    ('AMBIENT_FOOD','MACHINERY','CARGO-v1','ALLOW'),
    ('AMBIENT_FOOD','BUILDING','CARGO-v1','REVIEW'),  -- R8
    ('AMBIENT_FOOD','FEED_FERTILIZER','CARGO-v1','DENY'),  -- R6
    ('AMBIENT_FOOD','CHEMICAL','CARGO-v1','DENY'),  -- R5
    ('AMBIENT_FOOD','HAZARDOUS','CARGO-v1','DENY'),  -- R1
    ('AMBIENT_FOOD','OTHER','CARGO-v1','REVIEW'),  -- R2
    ('PRODUCE','PRODUCE','CARGO-v1','ALLOW'),
    ('CHILLED_FOOD','PRODUCE','CARGO-v1','REVIEW'),  -- R4
    ('FROZEN_FOOD','PRODUCE','CARGO-v1','DENY'),  -- R3
    ('PRODUCE','SEAFOOD','CARGO-v1','REVIEW'),  -- R4,R7
    ('GENERAL','PRODUCE','CARGO-v1','ALLOW'),
    ('APPLIANCE','PRODUCE','CARGO-v1','ALLOW'),
    ('FURNITURE','PRODUCE','CARGO-v1','ALLOW'),
    ('MACHINERY','PRODUCE','CARGO-v1','ALLOW'),
    ('BUILDING','PRODUCE','CARGO-v1','REVIEW'),  -- R8
    ('FEED_FERTILIZER','PRODUCE','CARGO-v1','DENY'),  -- R6
    ('CHEMICAL','PRODUCE','CARGO-v1','DENY'),  -- R5
    ('HAZARDOUS','PRODUCE','CARGO-v1','DENY'),  -- R1
    ('OTHER','PRODUCE','CARGO-v1','REVIEW'),  -- R2
    ('CHILLED_FOOD','CHILLED_FOOD','CARGO-v1','ALLOW'),
    ('CHILLED_FOOD','FROZEN_FOOD','CARGO-v1','DENY'),  -- R3
    ('CHILLED_FOOD','SEAFOOD','CARGO-v1','REVIEW'),  -- R7
    ('CHILLED_FOOD','GENERAL','CARGO-v1','REVIEW'),  -- R4
    ('APPLIANCE','CHILLED_FOOD','CARGO-v1','REVIEW'),  -- R4
    ('CHILLED_FOOD','FURNITURE','CARGO-v1','REVIEW'),  -- R4
    ('CHILLED_FOOD','MACHINERY','CARGO-v1','REVIEW'),  -- R4
    ('BUILDING','CHILLED_FOOD','CARGO-v1','REVIEW'),  -- R4,R8
    ('CHILLED_FOOD','FEED_FERTILIZER','CARGO-v1','DENY'),  -- R6
    ('CHEMICAL','CHILLED_FOOD','CARGO-v1','DENY'),  -- R5
    ('CHILLED_FOOD','HAZARDOUS','CARGO-v1','DENY'),  -- R1
    ('CHILLED_FOOD','OTHER','CARGO-v1','REVIEW'),  -- R2,R4
    ('FROZEN_FOOD','FROZEN_FOOD','CARGO-v1','ALLOW'),
    ('FROZEN_FOOD','SEAFOOD','CARGO-v1','DENY'),  -- R3
    ('FROZEN_FOOD','GENERAL','CARGO-v1','DENY'),  -- R3
    ('APPLIANCE','FROZEN_FOOD','CARGO-v1','DENY'),  -- R3
    ('FROZEN_FOOD','FURNITURE','CARGO-v1','DENY'),  -- R3
    ('FROZEN_FOOD','MACHINERY','CARGO-v1','DENY'),  -- R3
    ('BUILDING','FROZEN_FOOD','CARGO-v1','DENY'),  -- R3
    ('FEED_FERTILIZER','FROZEN_FOOD','CARGO-v1','DENY'),  -- R3,R6
    ('CHEMICAL','FROZEN_FOOD','CARGO-v1','DENY'),  -- R3,R5
    ('FROZEN_FOOD','HAZARDOUS','CARGO-v1','DENY'),  -- R1,R3
    ('FROZEN_FOOD','OTHER','CARGO-v1','DENY'),  -- R3
    ('SEAFOOD','SEAFOOD','CARGO-v1','ALLOW'),
    ('GENERAL','SEAFOOD','CARGO-v1','REVIEW'),  -- R4,R7
    ('APPLIANCE','SEAFOOD','CARGO-v1','REVIEW'),  -- R4,R7
    ('FURNITURE','SEAFOOD','CARGO-v1','REVIEW'),  -- R4,R7
    ('MACHINERY','SEAFOOD','CARGO-v1','REVIEW'),  -- R4,R7
    ('BUILDING','SEAFOOD','CARGO-v1','REVIEW'),  -- R4,R7,R8
    ('FEED_FERTILIZER','SEAFOOD','CARGO-v1','DENY'),  -- R6
    ('CHEMICAL','SEAFOOD','CARGO-v1','DENY'),  -- R5
    ('HAZARDOUS','SEAFOOD','CARGO-v1','DENY'),  -- R1
    ('OTHER','SEAFOOD','CARGO-v1','REVIEW'),  -- R2,R4,R7
    ('GENERAL','GENERAL','CARGO-v1','ALLOW'),
    ('APPLIANCE','GENERAL','CARGO-v1','ALLOW'),
    ('FURNITURE','GENERAL','CARGO-v1','ALLOW'),
    ('GENERAL','MACHINERY','CARGO-v1','ALLOW'),
    ('BUILDING','GENERAL','CARGO-v1','ALLOW'),
    ('FEED_FERTILIZER','GENERAL','CARGO-v1','REVIEW'),  -- R10
    ('CHEMICAL','GENERAL','CARGO-v1','ALLOW'),
    ('GENERAL','HAZARDOUS','CARGO-v1','DENY'),  -- R1
    ('GENERAL','OTHER','CARGO-v1','REVIEW'),  -- R2
    ('APPLIANCE','APPLIANCE','CARGO-v1','ALLOW'),
    ('APPLIANCE','FURNITURE','CARGO-v1','ALLOW'),
    ('APPLIANCE','MACHINERY','CARGO-v1','REVIEW'),  -- R9
    ('APPLIANCE','BUILDING','CARGO-v1','REVIEW'),  -- R8
    ('APPLIANCE','FEED_FERTILIZER','CARGO-v1','REVIEW'),  -- R10
    ('APPLIANCE','CHEMICAL','CARGO-v1','ALLOW'),
    ('APPLIANCE','HAZARDOUS','CARGO-v1','DENY'),  -- R1
    ('APPLIANCE','OTHER','CARGO-v1','REVIEW'),  -- R2
    ('FURNITURE','FURNITURE','CARGO-v1','ALLOW'),
    ('FURNITURE','MACHINERY','CARGO-v1','REVIEW'),  -- R9
    ('BUILDING','FURNITURE','CARGO-v1','REVIEW'),  -- R8
    ('FEED_FERTILIZER','FURNITURE','CARGO-v1','REVIEW'),  -- R10
    ('CHEMICAL','FURNITURE','CARGO-v1','REVIEW'),  -- R10
    ('FURNITURE','HAZARDOUS','CARGO-v1','DENY'),  -- R1
    ('FURNITURE','OTHER','CARGO-v1','REVIEW'),  -- R2
    ('MACHINERY','MACHINERY','CARGO-v1','ALLOW'),
    ('BUILDING','MACHINERY','CARGO-v1','ALLOW'),
    ('FEED_FERTILIZER','MACHINERY','CARGO-v1','ALLOW'),
    ('CHEMICAL','MACHINERY','CARGO-v1','ALLOW'),
    ('HAZARDOUS','MACHINERY','CARGO-v1','DENY'),  -- R1
    ('MACHINERY','OTHER','CARGO-v1','REVIEW'),  -- R2
    ('BUILDING','BUILDING','CARGO-v1','ALLOW'),
    ('BUILDING','FEED_FERTILIZER','CARGO-v1','ALLOW'),
    ('BUILDING','CHEMICAL','CARGO-v1','ALLOW'),
    ('BUILDING','HAZARDOUS','CARGO-v1','DENY'),  -- R1
    ('BUILDING','OTHER','CARGO-v1','REVIEW'),  -- R2
    ('FEED_FERTILIZER','FEED_FERTILIZER','CARGO-v1','ALLOW'),
    ('CHEMICAL','FEED_FERTILIZER','CARGO-v1','REVIEW'),  -- R10
    ('FEED_FERTILIZER','HAZARDOUS','CARGO-v1','DENY'),  -- R1
    ('FEED_FERTILIZER','OTHER','CARGO-v1','REVIEW'),  -- R2
    ('CHEMICAL','CHEMICAL','CARGO-v1','ALLOW'),
    ('CHEMICAL','HAZARDOUS','CARGO-v1','DENY'),  -- R1
    ('CHEMICAL','OTHER','CARGO-v1','REVIEW'),  -- R2
    ('HAZARDOUS','HAZARDOUS','CARGO-v1','DENY'),  -- R1
    ('HAZARDOUS','OTHER','CARGO-v1','DENY'),  -- R1
    ('OTHER','OTHER','CARGO-v1','REVIEW')  -- R2
ON CONFLICT DO NOTHING;
