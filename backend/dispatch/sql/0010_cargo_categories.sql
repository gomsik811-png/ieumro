-- 화물 종류 코드표(이슈 #32). 목록은 첫 버전이며 이름, 순서, 사용 여부는 행을 고쳐 바꾼다.
-- 이미 기사를 조회한 화물은 고칠 수 없으므로(REVISION_IN_USE) 기존 행은 채우지 않는다.
CREATE TABLE IF NOT EXISTS freight.cargo_categories (
    code text PRIMARY KEY CHECK (code ~ '^[A-Z][A-Z0-9_]*$'),
    name text NOT NULL UNIQUE CHECK (btrim(name) <> ''),
    default_mixing text NOT NULL DEFAULT 'REVIEW' CHECK (default_mixing IN ('ALLOW','DENY','REVIEW')),
    sort_order integer NOT NULL, active boolean NOT NULL DEFAULT true
);
INSERT INTO freight.cargo_categories(code,name,default_mixing,sort_order) VALUES
    ('PRODUCE','상온 농산물','REVIEW',10),('FRESH_PRODUCE','신선 농산물','REVIEW',20),
    ('FROZEN_FOOD','냉동식품','REVIEW',30),('PROCESSED_FOOD','가공식품','REVIEW',40),
    ('HOUSEHOLD','생활용품','REVIEW',50),('LIQUID','액체류','REVIEW',60),
    ('HAZARDOUS','위험물','DENY',70),('OTHER','기타','REVIEW',80)
ON CONFLICT (code) DO NOTHING;
ALTER TABLE freight.cargo_items ADD COLUMN IF NOT EXISTS category_code text REFERENCES freight.cargo_categories;
COMMENT ON TABLE freight.cargo_categories IS '화물 종류 · 등록 화면에서 고르는 종류 하나';
COMMENT ON COLUMN freight.cargo_categories.default_mixing IS 'cargo_compatibility에 쌍이 없을 때의 혼적 판정. 두 화물 중 더 엄격한 값(DENY, REVIEW, ALLOW 순)을 쓴다.';
COMMENT ON COLUMN freight.cargo_categories.active IS 'false면 새 요청에서 고를 수 없다. 이미 쓴 코드는 지우지 않고 숨긴다.';
COMMENT ON COLUMN freight.cargo_items.category_code IS '화물 종류 코드. 비어 있으면 종류를 고르지 않은 화물이며 혼적은 REVIEW로 본다. 자세한 품명은 cargo_category에 둔다.';
