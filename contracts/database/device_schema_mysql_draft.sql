-- HgCdTe detector-process database, MySQL 8.0 draft
-- Source: 碲镉汞红外探测器器件工艺参数抽取规范_v2.0.docx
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
--   * Every detector child table has a system-managed Record_ID and Device_ID
--     foreign key. Record_ID identifies the stored row without asserting a
--     scientific cardinality.
--   * Device_Master.Sample_ID is a logical cross-database link to the
--     material database and is intentionally not a physical MySQL FK here.
--   * Only explicit step/layer numbers receive business duplicate protection.

CREATE DATABASE IF NOT EXISTS infrared_devices
  CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE infrared_devices;

CREATE TABLE IF NOT EXISTS Literature_Meta (
  LIT_ID VARCHAR(64) NOT NULL COMMENT '文献编号 HgCdTe-DEV-YYYY-NNNN',
  DOI VARCHAR(512) NOT NULL COMMENT 'DOI；缺失时填 NULL_DOI:<MD5(标题+第一作者+年)>',
  Title TEXT NOT NULL COMMENT '原文标题',
  First_Author VARCHAR(255) NOT NULL COMMENT '第一作者姓氏',
  Authors_Full TEXT COMMENT '全部作者，分号分隔',
  Affiliation_First TEXT COMMENT '第一作者机构',
  Country_First VARCHAR(255) COMMENT '第一作者所在国/地区',
  Journal_or_Source VARCHAR(512) COMMENT '期刊/会议/学位授予单位',
  Year INT NOT NULL COMMENT '发表年份',
  `Volume / Issue / Pages` VARCHAR(255) COMMENT '卷期页',
  Document_Type VARCHAR(255) COMMENT '{article, conf, thesis, report, patent, review, SPIE_proc} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Language VARCHAR(64) COMMENT '{zh, en, ru, fr, de, ja} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Funding TEXT COMMENT '基金来源',
  Cited_By INT COMMENT '导入时被引数',
  PDF_Path TEXT COMMENT '本地 PDF 相对路径',
  OCR_Status VARCHAR(64) COMMENT '{native, ocr_clean, ocr_dirty} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Linked_Material_Lib TINYINT(1) COMMENT 'true/false 是否在材料生长数据集中有对应记录',
  Ingest_Date DATE COMMENT '本库录入日期',
  PRIMARY KEY (LIT_ID),
  CONSTRAINT chk_device_lit_linked_material
    CHECK (Linked_Material_Lib IS NULL OR Linked_Material_Lib IN (0, 1)),
  CONSTRAINT chk_d_Literature_Meta_Document_Type_054e18 CHECK (`Document_Type` IS NULL OR (`Document_Type` = 'NA' OR LOWER(TRIM(`Document_Type`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Literature_Meta_Language_9ba310 CHECK (`Language` IS NULL OR (`Language` = 'NA' OR LOWER(TRIM(`Language`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Literature_Meta_OCR_Status_3e3137 CHECK (`OCR_Status` IS NULL OR (`OCR_Status` = 'NA' OR LOWER(TRIM(`OCR_Status`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Device_Master (
  Device_ID VARCHAR(64) NOT NULL COMMENT '唯一器件编号',
  LIT_ID VARCHAR(64) NOT NULL COMMENT '外键 → Literature_Meta',
  Device_Alias VARCHAR(255) COMMENT '原文器件名/编号',
  Sample_ID VARCHAR(64) COMMENT '外键 → 材料生长数据集 Sample_Master；不可追溯填 NA',
  Device_Architecture VARCHAR(255) NOT NULL COMMENT '{n-on-p_planar, n-on-p_mesa, p-on-n_planar, p-on-n_mesa, DLPH, HDVIP, nBn, pBp, XBn, APD-SAGCM, APD-SAM, TwoColor} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Device_Format VARCHAR(255) COMMENT '{single_pixel, linear_array, FPA_2D, mini_array} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Wavelength_Band VARCHAR(255) NOT NULL COMMENT '{SWIR, MWIR, LWIR, VLWIR, Multi-band} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Cutoff_Wavelength_um DOUBLE NOT NULL COMMENT '50% 截止波长（μm）',
  Cutoff_Definition VARCHAR(255) COMMENT '{50%, 70%, 95%} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Absorber_Composition_x DOUBLE NOT NULL COMMENT '吸收层 Cd 摩尔分数 x',
  x_Method VARCHAR(255) COMMENT '{FTIR, PL, SIMS, EDS, XRD, calc} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Absorber_Thickness_um DOUBLE NOT NULL COMMENT '吸收层厚度（μm）',
  Absorber_Doping_Type VARCHAR(255) NOT NULL COMMENT '{n, p, intrinsic, compensated} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Absorber_Carrier_Concentration_cm3 DOUBLE COMMENT '吸收层载流子浓度（cm⁻³）',
  Junction_Type VARCHAR(255) NOT NULL COMMENT '见 Device_Architecture 取值（与之联动）',
  Junction_Shape VARCHAR(255) COMMENT '{square, rect, circle, hex} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Junction_Length_um DOUBLE COMMENT '矩形/方形长边（μm）',
  Junction_Width_um DOUBLE COMMENT '矩形/方形短边（μm）',
  Junction_Diameter_um DOUBLE COMMENT '圆形直径（μm）',
  Junction_Area_um2 DOUBLE NOT NULL COMMENT '结面积（μm²；圆形则 π(D/2)²）',
  Pixel_Pitch_um DOUBLE COMMENT 'FPA 像元中心距（μm）',
  Optical_Area_um2 DOUBLE COMMENT '实际光敏面积（μm²）',
  Fill_Factor_pct DOUBLE COMMENT '填充因子（%）',
  FPA_Format VARCHAR(255) COMMENT '如 320×256、640×512、1280×1024',
  Backside_Illumination TINYINT(1) COMMENT 'true/false',
  Substrate_Material VARCHAR(255) COMMENT '{CdZnTe, CdTe, GaAs, Si, Ge, sapphire} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Substrate_Removed TINYINT(1) COMMENT 'true/false（背面减薄/去除）',
  Annealed TINYINT(1) COMMENT 'true/false（与表 11 联动）',
  Free_Text_Summary TEXT COMMENT '200 字内摘要，便于 embedding 检索',
  Authors_Conclusion TEXT COMMENT '≤ 300 字作者关键结论，原话裁剪',
  Notes TEXT COMMENT '其他说明',
  CONSTRAINT chk_device_master_absorber_composition CHECK
    (Absorber_Composition_x >= 0 AND Absorber_Composition_x <= 1),
  CONSTRAINT chk_device_master_backside_illumination CHECK
    (Backside_Illumination IS NULL OR Backside_Illumination IN (0, 1)),
  CONSTRAINT chk_device_master_substrate_removed CHECK
    (Substrate_Removed IS NULL OR Substrate_Removed IN (0, 1)),
  CONSTRAINT chk_device_master_annealed CHECK
    (Annealed IS NULL OR Annealed IN (0, 1)),
  PRIMARY KEY (Device_ID),
  CONSTRAINT fk_device_literature
    FOREIGN KEY (LIT_ID) REFERENCES Literature_Meta (LIT_ID),
  CONSTRAINT chk_d_Device_Master_Device_Architecture_9ac917 CHECK ((`Device_Architecture` = 'NA' OR LOWER(TRIM(`Device_Architecture`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Device_Master_Device_Format_e0b8f3 CHECK (`Device_Format` IS NULL OR (`Device_Format` = 'NA' OR LOWER(TRIM(`Device_Format`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Device_Master_Wavelength_Band_b81775 CHECK ((`Wavelength_Band` = 'NA' OR LOWER(TRIM(`Wavelength_Band`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Device_Master_Cutoff_Definition_3f1296 CHECK (`Cutoff_Definition` IS NULL OR (`Cutoff_Definition` = 'NA' OR LOWER(TRIM(`Cutoff_Definition`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Device_Master_x_Method_711f6b CHECK (`x_Method` IS NULL OR (`x_Method` = 'NA' OR LOWER(TRIM(`x_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Device_Master_Absorber_Doping_Type_08197d CHECK ((`Absorber_Doping_Type` = 'NA' OR LOWER(TRIM(`Absorber_Doping_Type`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Device_Master_Junction_Shape_77e62e CHECK (`Junction_Shape` IS NULL OR (`Junction_Shape` = 'NA' OR LOWER(TRIM(`Junction_Shape`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Device_Master_Substrate_Material_022327 CHECK (`Substrate_Material` IS NULL OR (`Substrate_Material` = 'NA' OR LOWER(TRIM(`Substrate_Material`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Wafer_Source (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Device_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Growth_Method VARCHAR(255) COMMENT '{MBE, LPE, MOCVD, Bulk} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Growth_Vendor_Lab VARCHAR(255) COMMENT '材料生长来源（如 Raytheon, Sofradir, KIST）',
  Substrate_Vendor VARCHAR(255) COMMENT '衬底供应商',
  Substrate_Orientation VARCHAR(255) COMMENT '如 (211)B、(100)、(111)A',
  Buffer_Material VARCHAR(255) COMMENT '{CdTe, ZnTe, none} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Buffer_Thickness_um DOUBLE COMMENT '缓冲层厚度（μm）',
  As_grown_Type VARCHAR(255) COMMENT '{n, p, intrinsic, compensated} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Notes TEXT COMMENT '—',
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_wafer_device
    FOREIGN KEY (Device_ID) REFERENCES Device_Master (Device_ID),
  CONSTRAINT chk_d_Wafer_Source_Growth_Method_2170ca CHECK (`Growth_Method` IS NULL OR (`Growth_Method` = 'NA' OR LOWER(TRIM(`Growth_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Wafer_Source_Buffer_Material_907d49 CHECK (`Buffer_Material` IS NULL OR (`Buffer_Material` = 'NA' OR LOWER(TRIM(`Buffer_Material`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Wafer_Source_As_grown_Type_0c89b7 CHECK (`As_grown_Type` IS NULL OR (`As_grown_Type` = 'NA' OR LOWER(TRIM(`As_grown_Type`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Junction_Formation (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Device_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Method VARCHAR(255) NOT NULL COMMENT '{B_implant, As_implant, P_implant, ion_milling, Hg_vacancy_diffusion, In_diffusion, As_diffusion, MBE_in_situ_pn, MOCVD_in_situ_pn, laser_anneal} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Implant_Species VARCHAR(255) COMMENT '若注入：{B, As, As2, P, In, Sb, other}',
  Implant_Energy_keV DOUBLE COMMENT '注入能量（keV）',
  Implant_Dose_cm2 DOUBLE COMMENT '注入剂量（cm⁻²）',
  Implant_Tilt_deg DOUBLE COMMENT '注入角度（°）',
  Implant_Twist_deg DOUBLE COMMENT '扭转角（°）',
  Implant_Mask_Material VARCHAR(255) COMMENT '{photoresist, SiO2, SiN, multi} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Implant_Mask_Thickness_um DOUBLE COMMENT '掩模厚度（μm）',
  Implant_Multi_Energy TINYINT(1) COMMENT 'true/false（链式注入）',
  Implant_Energy_Profile TEXT COMMENT '若链式：能量-剂量序列文本（如 100keV/1e14;200keV/5e13）',
  Diffusion_Source TEXT COMMENT '扩散源种类与温度',
  Diffusion_Temp_C DOUBLE COMMENT '扩散温度（°C）',
  Diffusion_Time_min DOUBLE COMMENT '扩散时间（min）',
  Activation_Anneal_Temp_C DOUBLE COMMENT '激活退火温度（°C）',
  Activation_Anneal_Time_h DOUBLE COMMENT '激活退火时间（h）',
  Activation_Ambient VARCHAR(255) COMMENT '{Hg_saturated, vacuum, N2, Ar, H2} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Junction_Depth_um DOUBLE COMMENT '结深度（μm）',
  Notes TEXT COMMENT '—',
  CONSTRAINT chk_device_implant_species CHECK
    (Implant_Species IS NULL OR Implant_Species IN ('B','As','As2','P','In','Sb','other')),
  CONSTRAINT chk_device_implant_multi_energy CHECK
    (Implant_Multi_Energy IS NULL OR Implant_Multi_Energy IN (0, 1)),
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_junction_device
    FOREIGN KEY (Device_ID) REFERENCES Device_Master (Device_ID),
  CONSTRAINT chk_d_Junction_Formation_Method_e99803 CHECK ((`Method` = 'NA' OR LOWER(TRIM(`Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Junction_Formation_Implant_Mask_Material_0d3c6f CHECK (`Implant_Mask_Material` IS NULL OR (`Implant_Mask_Material` = 'NA' OR LOWER(TRIM(`Implant_Mask_Material`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Junction_Formation_Activation_Ambient_d89b44 CHECK (`Activation_Ambient` IS NULL OR (`Activation_Ambient` = 'NA' OR LOWER(TRIM(`Activation_Ambient`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Etching_Process (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Device_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Step_No INT NOT NULL COMMENT '本器件腐蚀序号（1,2,3…）',
  Etch_Type VARCHAR(255) NOT NULL COMMENT '{wet, dry_RIE, dry_ICP, dry_ECR, IBE, CAIBE, ALE} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Purpose VARCHAR(255) COMMENT '{mesa, isolation_trench, via, surface_clean, polish} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Mask_Material VARCHAR(255) NOT NULL COMMENT '{photoresist, SiO2, SiN, Ni, Cr, Al, Ti, multi-layer, none} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Mask_Thickness_nm DOUBLE COMMENT '掩模厚度（nm）',
  Wet_Etchant_System VARCHAR(255) COMMENT '若 wet：{Br2/HBr/H2O, Br2/MeOH, Br2/EG, Br2/lactic, HCl/H2O2, I2/HI, other}',
  Wet_Etchant_Composition TEXT COMMENT '完整配比（如 Br2:HBr:H2O=1:20:100）',
  Wet_Etch_Temp_C DOUBLE COMMENT '腐蚀温度（°C）',
  Wet_Etch_Time_s DOUBLE COMMENT '腐蚀时间（s）',
  Dry_Gas_Mix TEXT COMMENT '干法气体混合（如 CH4:H2:Ar=1:10:5 sccm）',
  Dry_Total_Flow_sccm DOUBLE COMMENT '总气体流量（sccm）',
  Chamber_Pressure_mTorr DOUBLE COMMENT '腔体压力（mTorr）',
  RF_Power_W DOUBLE COMMENT 'RF 功率（W）',
  ICP_Power_W DOUBLE COMMENT 'ICP 源功率（W）',
  DC_Bias_V DOUBLE COMMENT '自偏压/直流偏压（V）',
  Substrate_Temp_C DOUBLE COMMENT '样品台温度（°C）',
  Ion_Energy_eV DOUBLE COMMENT '若 IBE/CAIBE：离子能量（eV）',
  Ion_Beam_Current_mA DOUBLE COMMENT '离子束流（mA）',
  Etch_Rate_nm_per_min DOUBLE COMMENT '腐蚀速率（nm/min）',
  Selectivity_to_Mask VARCHAR(255) COMMENT '对掩模选择比（数值或文本 >5:1）',
  Selectivity_to_Stop VARCHAR(255) COMMENT '对停止层选择比',
  Endpoint_Detection VARCHAR(255) COMMENT '{OES, laser_interferometry, time, none} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Sidewall_Profile VARCHAR(255) COMMENT '{vertical, positive_taper, negative_taper, undercut, microtrench, scalloped} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Sidewall_Angle_deg DOUBLE COMMENT '侧壁角（°）',
  Mesa_Height_um DOUBLE COMMENT '若刻蚀台面：台面高度（μm）',
  Damage_Repair TEXT COMMENT '{none, anneal, wet_dip, plasma_treatment} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Equipment_Model VARCHAR(255) COMMENT '如 Oxford PlasmaPro 100 ICP',
  Notes TEXT COMMENT '如终点检测细节、去胶方式',
  PRIMARY KEY (Record_ID),
  CONSTRAINT uq_device_etching_step UNIQUE (Device_ID, Step_No),
  CONSTRAINT fk_etching_device
    FOREIGN KEY (Device_ID) REFERENCES Device_Master (Device_ID),
  CONSTRAINT chk_d_Etching_Process_Etch_Type_a823ec CHECK ((`Etch_Type` = 'NA' OR LOWER(TRIM(`Etch_Type`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Etching_Process_Purpose_5af29d CHECK (`Purpose` IS NULL OR (`Purpose` = 'NA' OR LOWER(TRIM(`Purpose`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Etching_Process_Mask_Material_f53479 CHECK ((`Mask_Material` = 'NA' OR LOWER(TRIM(`Mask_Material`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Etching_Process_Endpoint_Detection_03b005 CHECK (`Endpoint_Detection` IS NULL OR (`Endpoint_Detection` = 'NA' OR LOWER(TRIM(`Endpoint_Detection`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Etching_Process_Sidewall_Profile_75b576 CHECK (`Sidewall_Profile` IS NULL OR (`Sidewall_Profile` = 'NA' OR LOWER(TRIM(`Sidewall_Profile`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Etching_Process_Damage_Repair_c62f74 CHECK (`Damage_Repair` IS NULL OR (`Damage_Repair` = 'NA' OR LOWER(TRIM(`Damage_Repair`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Passivation (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Device_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Layer_No INT NOT NULL COMMENT '层序号（1=贴近吸收层）',
  Material VARCHAR(255) NOT NULL COMMENT '{CdTe, ZnS, CdS, SiO2, SiN, Si3N4, Al2O3, HfO2, AlN, anodic_oxide, multi} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Thickness_nm DOUBLE NOT NULL COMMENT '厚度（nm）',
  Deposition_Method VARCHAR(255) NOT NULL COMMENT '{thermal_evaporation, e-beam_evaporation, sputtering, PECVD, LPCVD, ALD, anodic, photochemical} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Deposition_Temp_C DOUBLE COMMENT '沉积温度（°C）',
  Deposition_Pressure_mTorr DOUBLE COMMENT '沉积压力（mTorr）',
  Source_Gas_Or_Precursor TEXT COMMENT '前驱体/源气体（如 TMA+H2O for ALD Al2O3）',
  Plasma_Power_W DOUBLE COMMENT '若 PECVD/sputter：功率（W）',
  Post_Anneal TINYINT(1) COMMENT 'true/false',
  Equipment_Model VARCHAR(255) COMMENT '—',
  Notes TEXT COMMENT '—',
  CONSTRAINT chk_device_passivation_post_anneal CHECK
    (Post_Anneal IS NULL OR Post_Anneal IN (0, 1)),
  PRIMARY KEY (Record_ID),
  CONSTRAINT uq_device_passivation_layer UNIQUE (Device_ID, Layer_No),
  CONSTRAINT fk_passivation_device
    FOREIGN KEY (Device_ID) REFERENCES Device_Master (Device_ID),
  CONSTRAINT chk_d_Passivation_Material_fdba71 CHECK ((`Material` = 'NA' OR LOWER(TRIM(`Material`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Passivation_Deposition_Method_38d6d0 CHECK ((`Deposition_Method` = 'NA' OR LOWER(TRIM(`Deposition_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Metallization (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Device_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Layer_No INT NOT NULL COMMENT '金属层序号',
  Function VARCHAR(255) COMMENT '{ohmic_contact_n, ohmic_contact_p, schottky, UBM, bump, interconnect} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Material VARCHAR(255) NOT NULL COMMENT '{In, Au, Cr/Au, Ti/Au, Ti/Pt/Au, Cr/Pt/Au, Al, Ag, Ni, multi} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Stack_Description TEXT COMMENT '如 Ti(20nm)/Pt(50nm)/Au(200nm)',
  Thickness_total_nm DOUBLE COMMENT '总厚度（nm）',
  Deposition_Method VARCHAR(255) COMMENT '{thermal_evap, e-beam_evap, sputter, electroplating, lift-off} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Patterning VARCHAR(255) COMMENT '{lift-off, etch-back, shadow_mask} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Bump_Diameter_um DOUBLE COMMENT '若 bump：直径（μm）',
  Bump_Height_um DOUBLE COMMENT 'bump 高度（μm）',
  Bump_Pitch_um DOUBLE COMMENT 'bump 间距（μm）',
  Contact_Resistance_Ohm_cm2 DOUBLE COMMENT '比接触电阻（Ω·cm²）',
  Notes TEXT COMMENT '—',
  PRIMARY KEY (Record_ID),
  CONSTRAINT uq_device_metallization_layer UNIQUE (Device_ID, Layer_No),
  CONSTRAINT fk_metallization_device
    FOREIGN KEY (Device_ID) REFERENCES Device_Master (Device_ID),
  CONSTRAINT chk_d_Metallization_Function_eb3f85 CHECK (`Function` IS NULL OR (`Function` = 'NA' OR LOWER(TRIM(`Function`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Metallization_Material_defb11 CHECK ((`Material` = 'NA' OR LOWER(TRIM(`Material`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Metallization_Deposition_Method_52dd23 CHECK (`Deposition_Method` IS NULL OR (`Deposition_Method` = 'NA' OR LOWER(TRIM(`Deposition_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Metallization_Patterning_452a11 CHECK (`Patterning` IS NULL OR (`Patterning` = 'NA' OR LOWER(TRIM(`Patterning`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Anti_Reflection (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Device_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Side VARCHAR(255) COMMENT '{front, back, both} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Layer_No INT NOT NULL COMMENT '层序号',
  Material VARCHAR(255) NOT NULL COMMENT '{ZnS, ZnSe, MgF2, YF3, BaF2, Ge, Si, multi} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Thickness_nm DOUBLE NOT NULL COMMENT '厚度（nm）',
  Design_Wavelength_um DOUBLE COMMENT '设计波长（μm）',
  Reflectance_pct DOUBLE COMMENT '残余反射率（%）',
  Deposition_Method VARCHAR(255) COMMENT '{thermal_evap, e-beam_evap, IAD, sputter} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Notes TEXT COMMENT '—',
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_ar_device
    FOREIGN KEY (Device_ID) REFERENCES Device_Master (Device_ID),
  CONSTRAINT chk_d_Anti_Reflection_Side_75693d CHECK (`Side` IS NULL OR (`Side` = 'NA' OR LOWER(TRIM(`Side`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Anti_Reflection_Material_2644c5 CHECK ((`Material` = 'NA' OR LOWER(TRIM(`Material`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Anti_Reflection_Deposition_Method_50b7fb CHECK (`Deposition_Method` IS NULL OR (`Deposition_Method` = 'NA' OR LOWER(TRIM(`Deposition_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Backside_Process (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Device_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Step VARCHAR(255) COMMENT '{lap, polish, chemo-mechanical, etch_thinning, AR, stress_relief} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Final_Substrate_Thickness_um DOUBLE COMMENT '最终衬底厚度（μm）',
  Substrate_Removed_Completely TINYINT(1) COMMENT 'true/false（衬底完全去除）',
  Etch_Stop_Method VARCHAR(255) COMMENT '{none, etch_stop_layer, time} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Process_Sequence_Text TEXT COMMENT '工序简述（文本）',
  Notes TEXT COMMENT '—',
  CONSTRAINT chk_device_backside_substrate_removed_completely CHECK
    (Substrate_Removed_Completely IS NULL OR Substrate_Removed_Completely IN (0, 1)),
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_backside_device
    FOREIGN KEY (Device_ID) REFERENCES Device_Master (Device_ID),
  CONSTRAINT chk_d_Backside_Process_Step_0a04b9 CHECK (`Step` IS NULL OR (`Step` = 'NA' OR LOWER(TRIM(`Step`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Backside_Process_Etch_Stop_Method_c353fb CHECK (`Etch_Stop_Method` IS NULL OR (`Etch_Stop_Method` = 'NA' OR LOWER(TRIM(`Etch_Stop_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Hybridization (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Device_ID VARCHAR(64) NOT NULL COMMENT '外键（FPA 才填）',
  ROIC_Vendor_Model VARCHAR(255) COMMENT 'ROIC 供应商与型号（如 ISC9809）',
  ROIC_Process_Node VARCHAR(255) COMMENT 'ROIC 工艺节点（如 0.18 μm CMOS）',
  Bonding_Method VARCHAR(255) COMMENT '{flip-chip, In-bump_compression, In-bump_reflow} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Bond_Temp_C DOUBLE COMMENT '焊接温度（°C）',
  Bond_Force_N DOUBLE COMMENT '施加力（N）',
  Alignment_Accuracy_um DOUBLE COMMENT '对准精度（μm）',
  Underfill_Material VARCHAR(255) COMMENT '欠填充胶（如 epoxy）',
  Underfill_Cure_Temp_C_Time_h TEXT COMMENT '固化温度时间（°C/h）',
  Hybrid_Yield_pct DOUBLE COMMENT '混成良率（%）',
  Notes TEXT COMMENT '—',
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_hybridization_device
    FOREIGN KEY (Device_ID) REFERENCES Device_Master (Device_ID),
  CONSTRAINT chk_d_Hybridization_Bonding_Method_0843ca CHECK (`Bonding_Method` IS NULL OR (`Bonding_Method` = 'NA' OR LOWER(TRIM(`Bonding_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Anneal_Device (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Device_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Step INT NOT NULL COMMENT '退火步骤序号（1,2,3…）',
  Anneal_Purpose VARCHAR(255) COMMENT '{junction_activation, passivation, defect_anneal, Hg_vacancy, sidewall_repair} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Temperature_C DOUBLE NOT NULL COMMENT '退火温度（°C）',
  Duration_h DOUBLE NOT NULL COMMENT '退火时间（h）',
  Ambient VARCHAR(255) NOT NULL COMMENT '{Hg_saturated, Te_rich, vacuum, H2, N2, Ar, forming_gas} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Hg_Source_Temp_C DOUBLE COMMENT 'Hg 源温（若 Hg 饱和气氛）',
  Ramp_Up_Rate_C_per_min DOUBLE COMMENT '升温速率',
  Ramp_Down_Rate_C_per_min DOUBLE COMMENT '降温速率',
  Equipment_Type VARCHAR(255) COMMENT '{tube_furnace, RTA, ampoule} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Notes TEXT COMMENT '—',
  PRIMARY KEY (Record_ID),
  CONSTRAINT uq_device_anneal_step UNIQUE (Device_ID, Step),
  CONSTRAINT fk_anneal_device
    FOREIGN KEY (Device_ID) REFERENCES Device_Master (Device_ID),
  CONSTRAINT chk_d_Anneal_Device_Anneal_Purpose_42f9c2 CHECK (`Anneal_Purpose` IS NULL OR (`Anneal_Purpose` = 'NA' OR LOWER(TRIM(`Anneal_Purpose`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Anneal_Device_Ambient_e8f900 CHECK ((`Ambient` = 'NA' OR LOWER(TRIM(`Ambient`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Anneal_Device_Equipment_Type_f9e734 CHECK (`Equipment_Type` IS NULL OR (`Equipment_Type` = 'NA' OR LOWER(TRIM(`Equipment_Type`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Doping_Profile (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Device_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Profile_Method VARCHAR(255) COMMENT '{SIMS, C-V, ECV, Hall_step, calc} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Direction VARCHAR(255) COMMENT '{depth, lateral} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Position_um DOUBLE NOT NULL COMMENT '深度或横向位置（μm）',
  Concentration_cm3 DOUBLE NOT NULL COMMENT '浓度（cm⁻³）',
  Carrier_Type VARCHAR(255) COMMENT '{n, p, total} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Notes TEXT COMMENT '—',
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_doping_profile_device
    FOREIGN KEY (Device_ID) REFERENCES Device_Master (Device_ID),
  CONSTRAINT chk_d_Doping_Profile_Profile_Method_a53969 CHECK (`Profile_Method` IS NULL OR (`Profile_Method` = 'NA' OR LOWER(TRIM(`Profile_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Doping_Profile_Direction_70d139 CHECK (`Direction` IS NULL OR (`Direction` = 'NA' OR LOWER(TRIM(`Direction`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Doping_Profile_Carrier_Type_627f9e CHECK (`Carrier_Type` IS NULL OR (`Carrier_Type` = 'NA' OR LOWER(TRIM(`Carrier_Type`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Performance_IV (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Device_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Test_Temperature_K DOUBLE NOT NULL COMMENT '测量温度（K）',
  Bias_V DOUBLE COMMENT '电流/电流密度测量点的外加偏压（V，反偏取负）；仅报告 R0A 时可空',
  Current_A DOUBLE COMMENT '电流（A）',
  Current_Density_A_cm2 DOUBLE COMMENT '电流密度（A/cm²）',
  Light_Condition VARCHAR(255) COMMENT '{dark, illuminated, BLIP_background} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  R0A_Ohm_cm2 DOUBLE COMMENT '若该行为零偏：R₀A（Ω·cm²）',
  Activation_Energy_eV DOUBLE COMMENT '若提供 Arrhenius 拟合 Ea（eV）',
  Mechanism VARCHAR(255) COMMENT '{diffusion, GR, BTB_tunneling, TAT, surface_leakage, mixed} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Notes TEXT COMMENT '—',
  CONSTRAINT chk_device_iv_bias_condition CHECK
    ((Current_A IS NULL AND Current_Density_A_cm2 IS NULL) OR Bias_V IS NOT NULL),
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_iv_device
    FOREIGN KEY (Device_ID) REFERENCES Device_Master (Device_ID),
  CONSTRAINT chk_d_Performance_IV_Light_Condition_c9c960 CHECK (`Light_Condition` IS NULL OR (`Light_Condition` = 'NA' OR LOWER(TRIM(`Light_Condition`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned'))),
  CONSTRAINT chk_d_Performance_IV_Mechanism_1a3fd8 CHECK (`Mechanism` IS NULL OR (`Mechanism` = 'NA' OR LOWER(TRIM(`Mechanism`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Performance_Spectral (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Device_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Test_Temperature_K DOUBLE NOT NULL COMMENT '测试温度（K）',
  Wavelength_um DOUBLE NOT NULL COMMENT '波长（μm）',
  Response_A_per_W DOUBLE COMMENT '响应率（A/W）',
  Response_relative DOUBLE COMMENT '归一化响应（0–1）',
  Bias_V DOUBLE COMMENT '偏压',
  Test_Method VARCHAR(255) COMMENT '{FTIR, monochromator, blackbody} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Notes TEXT COMMENT '—',
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_spectral_device
    FOREIGN KEY (Device_ID) REFERENCES Device_Master (Device_ID),
  CONSTRAINT chk_d_Performance_Spectral_Test_Method_9e2bbf CHECK (`Test_Method` IS NULL OR (`Test_Method` = 'NA' OR LOWER(TRIM(`Test_Method`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Performance_Detectivity (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Device_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Test_Temperature_K DOUBLE NOT NULL COMMENT '测试温度（K）',
  Bias_V DOUBLE NOT NULL COMMENT '偏压（V）',
  D_star_peak_Jones DOUBLE COMMENT '峰值波长 D*（Jones）',
  D_star_BB_Jones DOUBLE COMMENT '黑体 D*（Jones）',
  D_star_BLIP TINYINT(1) COMMENT 'true/false 是否达到 BLIP',
  BB_Temperature_K DOUBLE COMMENT '黑体温度（K）',
  FOV_deg DOUBLE COMMENT '视场角（半角，°）',
  FOV_f_number VARCHAR(255) COMMENT 'f/# 表示',
  Background_Temp_K DOUBLE COMMENT '背景温度（K）',
  Modulation_Freq_Hz DOUBLE COMMENT '调制频率（Hz）',
  Integration_Time_us DOUBLE COMMENT '积分时间（μs）',
  Responsivity_A_W_peak DOUBLE COMMENT '峰值波长响应率（A/W）',
  Responsivity_A_W_BB DOUBLE COMMENT '黑体响应率（A/W）',
  QE_external_pct DOUBLE COMMENT '外量子效率（%）',
  QE_internal_pct DOUBLE COMMENT '内量子效率（%）',
  AR_Coated TINYINT(1) COMMENT 'true/false（含 AR 镀膜）',
  Notes TEXT COMMENT '—',
  CONSTRAINT chk_device_detectivity_dstar_blip CHECK
    (D_star_BLIP IS NULL OR D_star_BLIP IN (0, 1)),
  CONSTRAINT chk_device_detectivity_ar_coated CHECK
    (AR_Coated IS NULL OR AR_Coated IN (0, 1)),
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_detectivity_device
    FOREIGN KEY (Device_ID) REFERENCES Device_Master (Device_ID)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Performance_Noise (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Device_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Test_Temperature_K DOUBLE NOT NULL COMMENT '测试温度（K）',
  Bias_V DOUBLE NOT NULL COMMENT '偏压（V）',
  Frequency_Hz DOUBLE COMMENT '频率点（Hz）',
  Noise_Current_A_per_sqrtHz DOUBLE COMMENT '噪声电流谱密度（A/√Hz）',
  Knee_Frequency_Hz DOUBLE COMMENT '1/f 拐点频率（Hz）',
  White_Noise_Floor_A_per_sqrtHz DOUBLE COMMENT '白噪声底（A/√Hz）',
  Dominant_Mechanism VARCHAR(255) COMMENT '{shot, Johnson, GR, 1/f, mixed} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Notes TEXT COMMENT '—',
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_noise_device
    FOREIGN KEY (Device_ID) REFERENCES Device_Master (Device_ID),
  CONSTRAINT chk_d_Performance_Noise_Dominant_Mechanism_5ed668 CHECK (`Dominant_Mechanism` IS NULL OR (`Dominant_Mechanism` = 'NA' OR LOWER(TRIM(`Dominant_Mechanism`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Performance_FPA (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Device_ID VARCHAR(64) NOT NULL COMMENT '外键（FPA 才填）',
  Test_Temperature_K DOUBLE NOT NULL COMMENT '测试温度（K）',
  Integration_Time_us DOUBLE COMMENT '积分时间（μs）',
  F_number DOUBLE COMMENT '光学 f/#',
  Background_Temp_K DOUBLE COMMENT '背景温度（K）',
  NETD_mK DOUBLE COMMENT 'NETD（mK）',
  NETD_Definition VARCHAR(255) COMMENT '{300K_scene, 295K_scene} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Operability_pct DOUBLE COMMENT '可工作像元率（%）',
  Operability_Criterion TEXT COMMENT '判据文本（如 |NETD - mean| < 2σ）',
  Uniformity_RMS_pct DOUBLE COMMENT '响应非均匀性（RMS, %）',
  Crosstalk_pct DOUBLE COMMENT '串扰（%）',
  MTF_at_Nyquist DOUBLE COMMENT 'Nyquist 频率处 MTF',
  FPA_Yield_pct DOUBLE COMMENT '整片良率（%）',
  Frame_Rate_Hz DOUBLE COMMENT '帧频（Hz）',
  Notes TEXT COMMENT '—',
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_fpa_device
    FOREIGN KEY (Device_ID) REFERENCES Device_Master (Device_ID),
  CONSTRAINT chk_d_Performance_FPA_NETD_Definition_1c0ed0 CHECK (`NETD_Definition` IS NULL OR (`NETD_Definition` = 'NA' OR LOWER(TRIM(`NETD_Definition`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Equipment (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Device_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Equipment_Type VARCHAR(255) NOT NULL COMMENT '{ICP, RIE, IBE, PECVD, LPCVD, ALD, evaporator, sputter, lithography, hybridizer} Explicit source terms outside this controlled list are retained verbatim; only uppercase NA is the reviewed missing-value sentinel.',
  Vendor_Model VARCHAR(255) COMMENT '如 ''Oxford PlasmaPro 100'', ''Cambridge NanoTech Savannah''',
  Base_Pressure_Torr DOUBLE COMMENT '本底真空（Torr）',
  Notes TEXT COMMENT '—',
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_device_equipment
    FOREIGN KEY (Device_ID) REFERENCES Device_Master (Device_ID),
  CONSTRAINT chk_d_Equipment_Equipment_Type_33d633 CHECK ((`Equipment_Type` = 'NA' OR LOWER(TRIM(`Equipment_Type`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS Quality_Tag_Provenance (
  Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统主键；不属于抽取规范字段',
  Device_ID VARCHAR(64) NOT NULL COMMENT '外键',
  Field_Name VARCHAR(255) NOT NULL COMMENT '目标字段全名（含表名前缀）',
  Source_Page INT COMMENT '证据页码（PDF 物理页）',
  Source_Locator VARCHAR(255) COMMENT '完整证据定位文本，例如 Fig. 10、Table I、Results/SWIR Devices、paragraph_idx=12',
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
  CONSTRAINT chk_device_quality_confidence CHECK
    (Confidence IS NULL OR (Confidence >= 0 AND Confidence <= 1)),
  CONSTRAINT chk_device_quality_conflict_flag CHECK
    (Conflict_Flag IS NULL OR Conflict_Flag IN (0, 1)),
  PRIMARY KEY (Record_ID),
  CONSTRAINT fk_device_quality
    FOREIGN KEY (Device_ID) REFERENCES Device_Master (Device_ID),
  CONSTRAINT chk_d_Quality_Tag_Provenance_Quality_Level_1d5d4b CHECK (`Quality_Level` IS NULL OR (`Quality_Level` = 'NA' OR LOWER(TRIM(`Quality_Level`)) NOT IN ('', 'other', 'unspecified', 'unspecifed', 'unknown', 'unk', 'n/a', 'na', 'not reported', 'not_reported', 'not-reported', 'not specified', 'not_specified', 'not-specified', 'not mentioned', 'not_mentioned', 'not-mentioned')))
) ENGINE=InnoDB;

CREATE INDEX idx_device_lit ON Device_Master (LIT_ID);
CREATE INDEX idx_device_sample ON Device_Master (Sample_ID);
CREATE INDEX idx_device_quality_field ON Quality_Tag_Provenance (Device_ID, Field_Name);
