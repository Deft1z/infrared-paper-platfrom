-- HgCdTe material-growth database, MySQL 8.0 draft
-- Source: 碲镉汞材料生长工艺参数抽取规范_v2.0.docx
-- Status: DRAFT FOR REVIEW. Do not use for production import yet.
-- Enum policy v4: approved CV values and explicit source-backed extensions are accepted verbatim; generic fallback placeholders are rejected; uppercase NA is review-only.
--
-- Design choices needing review:
--   * IDs and controlled text use VARCHAR(255); narrative fields use TEXT.
--   * Scientific numeric values use DOUBLE; integer semantics use INT.
--   * Only fields marked with '*' in the specification are mandatory data
--     fields and receive NOT NULL; importance='核心' alone does not.
--   * CV fields use nullable VARCHAR plus MySQL CHECK constraints where
--     vocabulary is currently defined.
--   * Every child row has a system-managed Record_ID. This identifies a stored
--     record without asserting that the corresponding scientific table is
--     repeatable; scientific cardinality is governed separately below.
--   * Only explicit step numbers receive business duplicate protection.

CREATE DATABASE IF NOT EXISTS infrared_materials
  CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE infrared_materials;

CREATE TABLE IF NOT EXISTS Literature_Meta (
  LIT_ID VARCHAR(64) NOT NULL COMMENT '文献编号 HgCdTe-YYYY-NNNN',
  DOI VARCHAR(512) NOT NULL COMMENT 'DOI；缺失时填 NULL_DOI:<MD5(标题+第一作者+年)>',
  Title TEXT NOT NULL COMMENT '原文标题',
  First_Author VARCHAR(255) NOT NULL COMMENT '第一作者姓氏',
  Authors_Full TEXT COMMENT '全部作者，分号分隔',
  Affiliation_First TEXT COMMENT '第一作者机构',
  Country_First VARCHAR(255) COMMENT '第一作者所在国/地区',
  Journal_or_Source VARCHAR(512) COMMENT '期刊/会议/学位授予单位',
  Year INT NOT NULL COMMENT '发表年份',
  `Volume / Issue / Pages` VARCHAR(255) COMMENT '卷期页',
  Document_Type VARCHAR(255) COMMENT '{article, conf, thesis, report, patent, review} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Language VARCHAR(64) COMMENT '{zh, en, ru, fr, de, ja} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Funding TEXT COMMENT '基金来源',
  Cited_By INT COMMENT '导入时被引数',
  PDF_Path TEXT COMMENT '本地 PDF 相对路径',
  OCR_Status VARCHAR(64) COMMENT '{native, ocr_clean, ocr_dirty} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Ingest_Date DATE COMMENT '本库录入日期',
  PRIMARY KEY (LIT_ID),
  CONSTRAINT chk_m_Literature_Meta_Document_Type_595099 CHECK (`Document_Type` IS NULL OR (`Document_Type` = 'NA' OR LOWER(TRIM(`Document_Type`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_Literature_Meta_Language_bc08f9 CHECK (`Language` IS NULL OR (`Language` = 'NA' OR LOWER(TRIM(`Language`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_Literature_Meta_OCR_Status_18c6eb CHECK (`OCR_Status` IS NULL OR (`OCR_Status` = 'NA' OR LOWER(TRIM(`OCR_Status`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Sample_Master (
  Sample_ID VARCHAR(64) NOT NULL COMMENT '唯一样品编号',
  LIT_ID VARCHAR(64) NOT NULL COMMENT '外键 → Literature_Meta',
  Sample_Alias VARCHAR(255) COMMENT '原文样品名/编号',
  Growth_Method VARCHAR(255) NOT NULL COMMENT '{MBE, LPE, MOCVD, ISOVPE, HWE, Bridgman, THM, SSR, Zone_Melting}. Map explicit ''zone melting'' or ''modified zone melting'' to Zone_Melting and preserve the raw phrase; do not map by similarity to Bridgman, THM, or SSR. Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Material_Form VARCHAR(255) COMMENT '{epi-layer, bulk, wafer-as-substrate} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Substrate_Material VARCHAR(255) NOT NULL COMMENT '{CdZnTe, CdTe, GaAs, Si, Ge, GaSb, sapphire} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Substrate_Orientation VARCHAR(255) NOT NULL COMMENT '如 (211)B、(100)、(111)A，含偏角',
  Substrate_Vendor VARCHAR(255) COMMENT '衬底厂家或来源',
  Buffer_Material VARCHAR(255) COMMENT '{CdTe, ZnTe, none} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Buffer_Thickness_um DOUBLE COMMENT '缓冲层厚度（μm）',
  Total_Thickness_um DOUBLE COMMENT '样品整体或晶锭总厚度（μm）；不用于单个命名功能层厚度',
  Layer_Thickness_um DOUBLE COMMENT 'Sample_Master所代表的单个材料层厚度（μm），如HgCdTe外延层；不包括衬底、缓冲层或其它层。每行只表示一个有证据支持的层。',
  Composition_x DOUBLE NOT NULL COMMENT 'Cd 摩尔分数（0–1）',
  x_Method VARCHAR(255) NOT NULL COMMENT '{FTIR, PL, SIMS, EDS, XRD, calc} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  x_Wavelength_um DOUBLE COMMENT '若 x 来自 FTIR/PL 截止波长',
  x_Uncertainty DOUBLE COMMENT '原文给出的 ± 值',
  x_Position VARCHAR(255) COMMENT '{surface, mid, interface, average} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Annealed TINYINT(1) COMMENT 'true/false（与表 9 联动）',
  Doped TINYINT(1) COMMENT 'true/false（与表 8 联动）',
  Free_Text_Summary TEXT COMMENT '200 字内摘要，便于 embedding 检索',
  Notes TEXT COMMENT '其他说明',
  CONSTRAINT chk_material_sample_composition_x CHECK
    (Composition_x >= 0 AND Composition_x <= 1),
  CONSTRAINT chk_material_sample_annealed CHECK
    (Annealed IS NULL OR Annealed IN (0, 1)),
  CONSTRAINT chk_material_sample_doped CHECK
    (Doped IS NULL OR Doped IN (0, 1)),
  PRIMARY KEY (Sample_ID),
  CONSTRAINT fk_sample_literature
    FOREIGN KEY (LIT_ID) REFERENCES Literature_Meta (LIT_ID),
  CONSTRAINT chk_m_Sample_Master_Growth_Method_d58835 CHECK ((`Growth_Method` = 'NA' OR LOWER(TRIM(`Growth_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_Sample_Master_Material_Form_248901 CHECK (`Material_Form` IS NULL OR (`Material_Form` = 'NA' OR LOWER(TRIM(`Material_Form`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_Sample_Master_Substrate_Material_7ebabc CHECK ((`Substrate_Material` = 'NA' OR LOWER(TRIM(`Substrate_Material`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_Sample_Master_Buffer_Material_432f6d CHECK (`Buffer_Material` IS NULL OR (`Buffer_Material` = 'NA' OR LOWER(TRIM(`Buffer_Material`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_Sample_Master_x_Method_bfb368 CHECK ((`x_Method` = 'NA' OR LOWER(TRIM(`x_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_Sample_Master_x_Position_07196a CHECK (`x_Position` IS NULL OR (`x_Position` = 'NA' OR LOWER(TRIM(`x_Position`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS MBE_Growth (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Sample_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Sub_Temp_TC_C DOUBLE COMMENT '热电偶读数（°C）',
  Sub_Temp_Pyro_C DOUBLE COMMENT '高温计读数（°C）',
  Sub_Temp_Calibrated_C DOUBLE COMMENT '校准后真实温度（°C）',
  Temp_Method_Note TEXT COMMENT '校准方法说明（如 In 焊接点 + 红外校正）',
  Hg_BEP_Torr DOUBLE COMMENT 'Hg 源 BEP（Torr）',
  Hg_Source_Temp_C DOUBLE COMMENT 'Hg 源温（°C）',
  Te_BEP_Torr DOUBLE COMMENT 'Te/CdTe 源 BEP（Torr）',
  Te_Source_Temp_C DOUBLE COMMENT 'Te 源温（°C）',
  Cd_BEP_Torr DOUBLE COMMENT '若有独立 Cd 源',
  Flux_Ratio_Type VARCHAR(255) COMMENT '{BEP_ratio, rate_ratio} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Hg_Te_Flux_Ratio DOUBLE COMMENT 'Hg/Te 比值',
  Cd_Te_Ratio DOUBLE COMMENT 'Cd/Te 或 CdTe/HgTe 比',
  Cd_Te_Ratio_Note TEXT COMMENT '比值定义说明',
  Growth_Rate_um_per_h_avg DOUBLE COMMENT '平均生长速率',
  Growth_Rate_um_per_h_inst DOUBLE COMMENT '瞬时（如 RHEED 振荡）',
  Rate_Method VARCHAR(255) COMMENT '{thickness_div_time, RHEED, in-situ_ellipsometer} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Growth_Time_min DOUBLE COMMENT '生长持续时间（min）',
  Chamber_Pressure_Torr DOUBLE COMMENT '生长时室内压强',
  RHEED_Pattern TEXT COMMENT '{streaky, spotty, mixed, none} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_mbe_sample
    FOREIGN KEY (Sample_ID) REFERENCES Sample_Master (Sample_ID),
  CONSTRAINT chk_m_MBE_Growth_Flux_Ratio_Type_a2f57e CHECK (`Flux_Ratio_Type` IS NULL OR (`Flux_Ratio_Type` = 'NA' OR LOWER(TRIM(`Flux_Ratio_Type`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_MBE_Growth_Rate_Method_dc5fca CHECK (`Rate_Method` IS NULL OR (`Rate_Method` = 'NA' OR LOWER(TRIM(`Rate_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_MBE_Growth_RHEED_Pattern_42e2cc CHECK (`RHEED_Pattern` IS NULL OR (`RHEED_Pattern` = 'NA' OR LOWER(TRIM(`RHEED_Pattern`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS LPE_Growth (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Sample_ID VARCHAR(64) NOT NULL COMMENT '外键',
  LPE_Sub_Method VARCHAR(255) COMMENT '{slider, dipping, tipping, infinite_melt} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Solvent_Type VARCHAR(255) COMMENT '{Te-rich, Hg-rich, mixed} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Melt_Composition_x DOUBLE COMMENT '熔体中 Cd 比例',
  Melt_Mass_g DOUBLE COMMENT '熔体质量（g）',
  Growth_Temp_C DOUBLE NOT NULL COMMENT '生长温度（°C）',
  Cooling_Rate_C_per_min DOUBLE COMMENT '降温速率',
  Growth_Time_min DOUBLE COMMENT '生长时间',
  Hg_Overpressure_atm DOUBLE COMMENT 'Hg 蒸气分压（atm）',
  Atmosphere VARCHAR(255) COMMENT '{H2, N2, Ar, vacuum} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Saturation_Method VARCHAR(255) COMMENT '{stepped, programmed_cooling, transient} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Notes TEXT COMMENT '其他工艺细节',
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_lpe_sample
    FOREIGN KEY (Sample_ID) REFERENCES Sample_Master (Sample_ID),
  CONSTRAINT chk_m_LPE_Growth_LPE_Sub_Method_96945f CHECK (`LPE_Sub_Method` IS NULL OR (`LPE_Sub_Method` = 'NA' OR LOWER(TRIM(`LPE_Sub_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_LPE_Growth_Solvent_Type_16f611 CHECK (`Solvent_Type` IS NULL OR (`Solvent_Type` = 'NA' OR LOWER(TRIM(`Solvent_Type`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_LPE_Growth_Atmosphere_53283e CHECK (`Atmosphere` IS NULL OR (`Atmosphere` = 'NA' OR LOWER(TRIM(`Atmosphere`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_LPE_Growth_Saturation_Method_a87ad4 CHECK (`Saturation_Method` IS NULL OR (`Saturation_Method` = 'NA' OR LOWER(TRIM(`Saturation_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS MOCVD_Growth (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Sample_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Reactor_Type VARCHAR(255) COMMENT '{horizontal, vertical, IMP} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Hg_Source_Type VARCHAR(255) COMMENT '{elemental, DMHg} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Te_Source VARCHAR(255) COMMENT '{DMTe, DETe, DiPTe} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Cd_Source VARCHAR(255) COMMENT '{DMCd, DECd} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Carrier_Gas VARCHAR(255) COMMENT '{H2, N2, He} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Reactor_Pressure_Torr DOUBLE COMMENT '反应室压强',
  Growth_Temp_C DOUBLE NOT NULL COMMENT '生长温度',
  VI_II_Ratio DOUBLE COMMENT 'VI/II 摩尔比',
  Hg_Partial_Pressure_atm DOUBLE COMMENT 'Hg 分压',
  Source_Flow_Rate TEXT COMMENT '总流量与各源流量（含单位）',
  Growth_Time_min DOUBLE COMMENT '生长时间',
  IMP_Period_s DOUBLE COMMENT '若 IMP 工艺，CdTe/HgTe 周期长度',
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_mocvd_sample
    FOREIGN KEY (Sample_ID) REFERENCES Sample_Master (Sample_ID),
  CONSTRAINT chk_m_MOCVD_Growth_Reactor_Type_aa7e5e CHECK (`Reactor_Type` IS NULL OR (`Reactor_Type` = 'NA' OR LOWER(TRIM(`Reactor_Type`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_MOCVD_Growth_Hg_Source_Type_3f4c91 CHECK (`Hg_Source_Type` IS NULL OR (`Hg_Source_Type` = 'NA' OR LOWER(TRIM(`Hg_Source_Type`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_MOCVD_Growth_Te_Source_1e4b10 CHECK (`Te_Source` IS NULL OR (`Te_Source` = 'NA' OR LOWER(TRIM(`Te_Source`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_MOCVD_Growth_Cd_Source_c785ff CHECK (`Cd_Source` IS NULL OR (`Cd_Source` = 'NA' OR LOWER(TRIM(`Cd_Source`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_MOCVD_Growth_Carrier_Gas_e31b7f CHECK (`Carrier_Gas` IS NULL OR (`Carrier_Gas` = 'NA' OR LOWER(TRIM(`Carrier_Gas`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Bulk_Growth (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Sample_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Bulk_Method VARCHAR(255) NOT NULL COMMENT '{Bridgman_vertical, Bridgman_horizontal, THM, SSR, accelerated_crucible} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Charge_Composition TEXT COMMENT '原料成分（mol%）',
  Sealed_Ampoule TINYINT(1) COMMENT 'true/false',
  Crucible_Material VARCHAR(255) COMMENT '{quartz, BN, graphite} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Tmax_C DOUBLE COMMENT '最高温度',
  Translation_Rate_mm_per_h DOUBLE COMMENT '拉速 / 区移速度',
  Gradient_C_per_cm DOUBLE COMMENT '炉内温度梯度',
  Total_Time_h DOUBLE COMMENT '总生长/凝固时间',
  Annealed_Postgrowth TINYINT(1) COMMENT 'true/false',
  Wafer_Cut_Orientation VARCHAR(255) COMMENT '切片晶向',
  Notes TEXT COMMENT '—',
  CONSTRAINT chk_material_bulk_sealed_ampoule CHECK
    (Sealed_Ampoule IS NULL OR Sealed_Ampoule IN (0, 1)),
  CONSTRAINT chk_material_bulk_annealed_postgrowth CHECK
    (Annealed_Postgrowth IS NULL OR Annealed_Postgrowth IN (0, 1)),
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_bulk_sample
    FOREIGN KEY (Sample_ID) REFERENCES Sample_Master (Sample_ID),
  CONSTRAINT chk_m_Bulk_Growth_Bulk_Method_550612 CHECK ((`Bulk_Method` = 'NA' OR LOWER(TRIM(`Bulk_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_Bulk_Growth_Crucible_Material_8695fe CHECK (`Crucible_Material` IS NULL OR (`Crucible_Material` = 'NA' OR LOWER(TRIM(`Crucible_Material`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Substrate_Prep (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Sample_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Chemical_Cleaning_Sequence TEXT COMMENT '如 ''TCE→acetone→methanol→Br-MeOH(0.5%)→DI''',
  BrMeOH_Concentration_pct DOUBLE COMMENT 'Br-甲醇浓度（%）',
  Etch_Time_s DOUBLE COMMENT '腐蚀时间',
  Mounting_Method VARCHAR(255) COMMENT '{In-bonded, Mo-block, free-standing} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Deox_Temp_C DOUBLE COMMENT '脱氧/烘烤温度',
  Deox_Time_min DOUBLE COMMENT '脱氧时间',
  Notes TEXT COMMENT '—',
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_prep_sample
    FOREIGN KEY (Sample_ID) REFERENCES Sample_Master (Sample_ID),
  CONSTRAINT chk_m_Substrate_Prep_Mounting_Method_265e41 CHECK (`Mounting_Method` IS NULL OR (`Mounting_Method` = 'NA' OR LOWER(TRIM(`Mounting_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Doping (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Sample_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Doping_Type VARCHAR(255) NOT NULL COMMENT '{n, p, intrinsic, compensated} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Doping_Stage VARCHAR(255) COMMENT '{in-situ, ion-implant, diffusion, post-anneal} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Dopant VARCHAR(255) NOT NULL COMMENT '{In, As, As2, Sb, I, Hg-vacancy, Au} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Dopant_BEP_Torr DOUBLE COMMENT '若 in-situ 且为 BEP',
  Dopant_Source_Temp_C DOUBLE COMMENT '若 in-situ 且为源温',
  Implant_Energy_keV DOUBLE COMMENT '若 ion-implant',
  Implant_Dose_cm2 DOUBLE COMMENT '剂量（cm⁻²）',
  Target_Carrier_Concentration_cm3 DOUBLE COMMENT '设计载流子浓度',
  Activation_Method VARCHAR(255) COMMENT '{anneal, none} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Notes TEXT COMMENT '—',
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_doping_sample
    FOREIGN KEY (Sample_ID) REFERENCES Sample_Master (Sample_ID),
  CONSTRAINT chk_m_Doping_Doping_Type_3795ce CHECK ((`Doping_Type` = 'NA' OR LOWER(TRIM(`Doping_Type`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_Doping_Doping_Stage_bd40b5 CHECK (`Doping_Stage` IS NULL OR (`Doping_Stage` = 'NA' OR LOWER(TRIM(`Doping_Stage`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_Doping_Dopant_5d5c34 CHECK ((`Dopant` = 'NA' OR LOWER(TRIM(`Dopant`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_Doping_Activation_Method_556dd4 CHECK (`Activation_Method` IS NULL OR (`Activation_Method` = 'NA' OR LOWER(TRIM(`Activation_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Anneal (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Sample_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Step INT NOT NULL COMMENT '退火步骤序号（1,2,3...）',
  Anneal_Purpose VARCHAR(255) COMMENT '{p_to_n, n_to_p, vacancy_filling, defect_anneal} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Temperature_C DOUBLE NOT NULL COMMENT '退火温度（°C）',
  Duration_h DOUBLE NOT NULL COMMENT '退火时间（h）',
  Ambient VARCHAR(255) NOT NULL COMMENT '{Hg_saturated, Te_rich, vacuum, H2, N2, Ar} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Hg_Source_Temp_C DOUBLE COMMENT 'Hg 源温（若 Hg 饱和气氛）',
  Ramp_Up_Rate_C_per_min DOUBLE COMMENT '升温速率',
  Ramp_Down_Rate_C_per_min DOUBLE COMMENT '降温速率',
  Notes TEXT COMMENT '—',
  PRIMARY KEY (Record_ID),
  CONSTRAINT uq_material_anneal_sample_step UNIQUE (Sample_ID, Step),
  CONSTRAINT fk_anneal_sample
    FOREIGN KEY (Sample_ID) REFERENCES Sample_Master (Sample_ID),
  CONSTRAINT chk_m_Anneal_Anneal_Purpose_7bebf0 CHECK (`Anneal_Purpose` IS NULL OR (`Anneal_Purpose` = 'NA' OR LOWER(TRIM(`Anneal_Purpose`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_Anneal_Ambient_459487 CHECK ((`Ambient` = 'NA' OR LOWER(TRIM(`Ambient`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Electrical_Properties (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Sample_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Test_Temperature_K DOUBLE NOT NULL COMMENT '测量温度（K）',
  Magnetic_Field_T DOUBLE COMMENT '霍尔测试磁场',
  Carrier_Type VARCHAR(255) NOT NULL COMMENT '{n, p} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Carrier_Concentration_active_cm3 DOUBLE NOT NULL COMMENT '霍尔活化浓度',
  Carrier_Concentration_total_cm3 DOUBLE COMMENT 'SIMS 总浓度',
  Mobility_cm2_Vs DOUBLE NOT NULL COMMENT '迁移率',
  Resistivity_Ohm_cm DOUBLE COMMENT '电阻率',
  Minority_Lifetime_us DOUBLE COMMENT '少子寿命',
  Lifetime_Method VARCHAR(255) COMMENT '{microwave_PCD, photoconductive_decay} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  R0A_Ohm_cm2 DOUBLE COMMENT '若 p-n 结测得',
  Notes TEXT COMMENT '—',
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_electrical_sample
    FOREIGN KEY (Sample_ID) REFERENCES Sample_Master (Sample_ID),
  CONSTRAINT chk_m_Electrical_Properties_Carrier_Type_1a0197 CHECK ((`Carrier_Type` = 'NA' OR LOWER(TRIM(`Carrier_Type`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_Electrical_Properties_Lifetime_Method_05ea39 CHECK (`Lifetime_Method` IS NULL OR (`Lifetime_Method` = 'NA' OR LOWER(TRIM(`Lifetime_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Optical_Properties (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Sample_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Lambda_Cutoff_um DOUBLE COMMENT '50% 截止波长',
  Test_Temperature_K DOUBLE COMMENT '测试温度',
  Cutoff_Definition VARCHAR(255) COMMENT '{50%, 70%, 95%} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  FTIR_Peak_um DOUBLE COMMENT '透射峰位置',
  FTIR_Range_um VARCHAR(255) COMMENT '如 ''2-25''',
  PL_Peak_um DOUBLE COMMENT 'PL 峰位',
  PL_FWHM_meV DOUBLE COMMENT 'PL 半峰宽（meV）',
  PL_Excitation VARCHAR(255) COMMENT '激发波长 + 功率',
  Quantum_Efficiency_pct DOUBLE COMMENT '量子效率（%）',
  Notes TEXT COMMENT '—',
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_optical_sample
    FOREIGN KEY (Sample_ID) REFERENCES Sample_Master (Sample_ID),
  CONSTRAINT chk_m_Optical_Properties_Cutoff_Definition_f356cf CHECK (`Cutoff_Definition` IS NULL OR (`Cutoff_Definition` = 'NA' OR LOWER(TRIM(`Cutoff_Definition`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Surface_Morphology (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Sample_ID VARCHAR(64) NOT NULL COMMENT '外键',
  AFM_Area_um2 VARCHAR(255) COMMENT 'AFM 扫描区域（如 10×10）',
  RMS_Roughness_nm DOUBLE COMMENT 'RMS 粗糙度（nm）',
  Hillock_Density_cm2 DOUBLE COMMENT '丘陵缺陷密度',
  Microvoid_Density_cm2 DOUBLE COMMENT '微胞缺陷密度',
  EPD_cm2 DOUBLE COMMENT '腐蚀坑面密度（cm⁻²；单位是每平方厘米，不是面积cm²）',
  EPD_Etchant VARCHAR(255) COMMENT '腐蚀剂（如 Polisser、HBr-Br2）',
  Dislocation_Density_TEM_cm2 DOUBLE COMMENT 'TEM 位错密度',
  XRD_Reflection VARCHAR(255) COMMENT '如 (224)、(004)',
  XRD_Geometry VARCHAR(255) COMMENT '{symmetric, asymmetric, GIXRD} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  XRD_FWHM_arcsec DOUBLE COMMENT '半峰宽（弧秒）',
  Notes TEXT COMMENT '—',
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_surface_sample
    FOREIGN KEY (Sample_ID) REFERENCES Sample_Master (Sample_ID),
  CONSTRAINT chk_m_Surface_Morphology_XRD_Geometry_4f97dc CHECK (`XRD_Geometry` IS NULL OR (`XRD_Geometry` = 'NA' OR LOWER(TRIM(`XRD_Geometry`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Composition_Profile (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Sample_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Profile_Method VARCHAR(255) COMMENT '{SIMS, PL_mapping, FTIR_mapping, EDS_line} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Direction VARCHAR(255) COMMENT '{depth, lateral} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Position_um DOUBLE COMMENT '深度或横向位置（μm）',
  Composition_x DOUBLE COMMENT '该位置 x 值',
  x_Uncertainty DOUBLE COMMENT '若给出 ±',
  Notes TEXT COMMENT '—',
  CONSTRAINT chk_material_profile_composition_x CHECK
    (Composition_x IS NULL OR (Composition_x >= 0 AND Composition_x <= 1)),
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_composition_sample
    FOREIGN KEY (Sample_ID) REFERENCES Sample_Master (Sample_ID),
  CONSTRAINT chk_m_Composition_Profile_Profile_Method_f503aa CHECK (`Profile_Method` IS NULL OR (`Profile_Method` = 'NA' OR LOWER(TRIM(`Profile_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_m_Composition_Profile_Direction_61e289 CHECK (`Direction` IS NULL OR (`Direction` = 'NA' OR LOWER(TRIM(`Direction`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Equipment (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Sample_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Equipment_Type VARCHAR(255) COMMENT '与 Growth_Method 对应',
  Vendor_Model VARCHAR(255) COMMENT '如 ''Riber 32P'', ''VG V80H'', ''Aixtron 3×2''''',
  Base_Pressure_Torr DOUBLE COMMENT '本底真空',
  Source_Cells TEXT COMMENT '源炉构成（如 ''Hg, CdTe, Te, In''）',
  In_Situ_Diagnostics TEXT COMMENT '{RHEED, ellipsometry, pyrometer, none} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Notes TEXT COMMENT '—',
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_equipment_sample
    FOREIGN KEY (Sample_ID) REFERENCES Sample_Master (Sample_ID),
  CONSTRAINT chk_m_Equipment_In_Situ_Diagnostics_667287 CHECK (`In_Situ_Diagnostics` IS NULL OR (`In_Situ_Diagnostics` = 'NA' OR LOWER(TRIM(`In_Situ_Diagnostics`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Characterization_Others (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Sample_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Technique VARCHAR(255) NOT NULL COMMENT '{SIMS, XPS, AES, TEM, XRD, ICP-MS} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Parameter VARCHAR(255) NOT NULL COMMENT '参数名（如 ''C_concentration''）',
  Value DOUBLE NOT NULL COMMENT '数值',
  Unit VARCHAR(64) COMMENT '单位（CV）',
  Test_Conditions TEXT COMMENT '测试条件文字描述',
  Notes TEXT COMMENT '—',
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_characterization_sample
    FOREIGN KEY (Sample_ID) REFERENCES Sample_Master (Sample_ID),
  CONSTRAINT chk_m_Characterization_Other_Technique_7520e7 CHECK ((`Technique` = 'NA' OR LOWER(TRIM(`Technique`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Quality_Tag_Provenance (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Sample_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Field_Name VARCHAR(255) NOT NULL COMMENT '目标字段全名（含表名前缀）',
  Source_Page INT COMMENT '证据页码（PDF 物理页）',
  Source_Locator VARCHAR(255) COMMENT '完整证据定位文本，例如 Fig. 3、Table II、Methods/Growth、paragraph_idx=12',
  Raw_Value TEXT COMMENT '原文原值（含单位）',
  Raw_Unit VARCHAR(64) COMMENT '原文单位',
  Quality_Level VARCHAR(16) COMMENT '{A, B, C}（见第 9 章） Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Confidence DOUBLE COMMENT '0.0–1.0',
  Extracted_By VARCHAR(255) COMMENT '抽取员工号或代号',
  Extracted_At DATETIME COMMENT '抽取时间戳（ISO-8601）',
  Reviewed_By VARCHAR(255) COMMENT '复核员',
  Reviewed_At DATETIME COMMENT '复核时间戳',
  Conflict_Flag TINYINT(1) COMMENT 'true/false（多源冲突）',
  Notes TEXT COMMENT '—',
  CONSTRAINT chk_material_quality_confidence CHECK
    (Confidence IS NULL OR (Confidence >= 0 AND Confidence <= 1)),
  CONSTRAINT chk_material_quality_conflict_flag CHECK
    (Conflict_Flag IS NULL OR Conflict_Flag IN (0, 1)),
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_quality_sample
    FOREIGN KEY (Sample_ID) REFERENCES Sample_Master (Sample_ID),
  CONSTRAINT chk_m_Quality_Tag_Provenance_Quality_Level_dd7d1b CHECK (`Quality_Level` IS NULL OR (`Quality_Level` = 'NA' OR LOWER(TRIM(`Quality_Level`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE INDEX idx_sample_lit ON Sample_Master (LIT_ID);
CREATE INDEX idx_quality_field ON Quality_Tag_Provenance (Sample_ID, Field_Name);
