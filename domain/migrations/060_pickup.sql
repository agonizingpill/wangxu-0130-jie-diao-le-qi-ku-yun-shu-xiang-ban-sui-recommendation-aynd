-- 领箱点验 · 班次同材质成对出库
-- 四只实箱（两只 wood 木箱试吊赶晚车、两只 foam 泡棉箱试压赶早展），
-- 每只箱可挂多张装箱荐单（recommendations），名册按箱号去重；
-- 班号是领验回执的幂等键，重试返回原回执、不重复扣箱。

CREATE TABLE IF NOT EXISTS pickup_boxes (
    box_ref TEXT PRIMARY KEY CHECK(length(box_ref) BETWEEN 1 AND 80),  -- 箱号
    material TEXT NOT NULL CHECK(material IN ('wood','foam')),          -- 同材质配对依据（cases.shell）
    source_case_ref TEXT,                                               -- 关联 cases_current.ref（名册来源）
    recommendation_count INTEGER NOT NULL DEFAULT 0 CHECK(recommendation_count >= 0), -- 该箱挂的荐单数
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','claimed')),
    shift_no TEXT,                                                      -- 领走该箱的班号
    claimed_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 待领箱数的高频读路径：部分索引 + 材质复合索引，20 次连查均为索引聚合。
CREATE INDEX IF NOT EXISTS pickup_boxes_pending ON pickup_boxes(status) WHERE status='pending';
CREATE INDEX IF NOT EXISTS pickup_boxes_material_status ON pickup_boxes(material, status, box_ref);
CREATE INDEX IF NOT EXISTS pickup_boxes_shift ON pickup_boxes(shift_no) WHERE shift_no IS NOT NULL;

CREATE TABLE IF NOT EXISTS pickup_shifts (
    shift_no TEXT PRIMARY KEY CHECK(length(shift_no) BETWEEN 1 AND 80),  -- 班号（幂等键）
    material TEXT NOT NULL CHECK(material IN ('wood','foam')),           -- 本班领取的材质
    device TEXT CHECK(device IS NULL OR length(device) BETWEEN 1 AND 80),-- 每班只开一台设备
    status TEXT NOT NULL DEFAULT 'checked_out' CHECK(status IN ('checked_out')),
    box_refs TEXT NOT NULL CHECK(length(box_refs) BETWEEN 2 AND 1000),  -- 箱号 JSON 数组（确定性顺序）
    pair_size INTEGER NOT NULL DEFAULT 2 CHECK(pair_size = 2),           -- 每班两只、凑对才出库
    remaining_total INTEGER NOT NULL CHECK(remaining_total >= 0),       -- 领验后当时全仓待领箱数快照
    remaining_material INTEGER NOT NULL CHECK(remaining_material >= 0),  -- 领验后当时同材质待领数快照
    request_digest TEXT NOT NULL CHECK(length(request_digest) = 64),     -- 同班号不同请求体的冲突检测
    source TEXT NOT NULL DEFAULT 'operator' CHECK(length(source) BETWEEN 1 AND 80),
    result_json TEXT NOT NULL,                                          -- 完整领验回执（重试原样返回）
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS pickup_items (
    shift_no TEXT NOT NULL REFERENCES pickup_shifts(shift_no),
    box_ref TEXT NOT NULL PRIMARY KEY REFERENCES pickup_boxes(box_ref), -- 一只箱只能被一个班领走
    material TEXT NOT NULL CHECK(material IN ('wood','foam')),
    position INTEGER NOT NULL CHECK(position IN (1, 2)),                -- 头两个名额（配对槽位）
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(shift_no, position)
);
CREATE INDEX IF NOT EXISTS pickup_items_shift ON pickup_items(shift_no, position);

-- 待领箱数计数表：与扣箱在同一事务内刷新，供毫秒级连查。
CREATE TABLE IF NOT EXISTS pickup_counters (
    scope TEXT PRIMARY KEY CHECK(scope IN ('total','wood','foam')),
    pending INTEGER NOT NULL DEFAULT 0 CHECK(pending >= 0),
    claimed INTEGER NOT NULL DEFAULT 0 CHECK(claimed >= 0),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
INSERT OR IGNORE INTO pickup_counters(scope, pending, claimed) VALUES ('total', 0, 0);
INSERT OR IGNORE INTO pickup_counters(scope, pending, claimed) VALUES ('wood', 0, 0);
INSERT OR IGNORE INTO pickup_counters(scope, pending, claimed) VALUES ('foam', 0, 0);
