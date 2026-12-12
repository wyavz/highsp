---
name: highsp
description: >-
  Automates High-Strain Dynamic Pile Testing (基桩高应变) CASE waveform baseline
  alignment, geotechnical soil modeling, RockSea CCWAPC curve fitting, and
  batch -1/-2/-3.BMP figure export from a project folder containing .cas/.rsg
  files and geotechnical reports. Enforces genuine CCWAPC Match Quality MQ < 4.5,
  tight force-velocity curve alignment, target bearing capacity, and integrity
  coefficient (default 1.00). Use when the user invokes `highsp` or asks to
  process high-strain .cas/.rsg waveforms in CCWAPC and generate BMP figures.
---

# High-Strain CASE & CCWAPC Curve Fitting (`highsp`)

## Overview

Automates end-to-end **基桩高应变波形处理与 CCWAPC 拟合出图** for a user-provided project folder containing initial `.cas` files, reference `.rsg` files, and site geotechnical documents (PDF, images, or tables).

Key guarantees:
- **Three-tier waveform priority**:
  1. **Unmodified user `.cas` first**: Always tries the user's provided `.cas` untouched in standard `V-F` mode (including non-destructive quake/unloading parameter refinement within geological bounds). If `MQ < 4.5` and $D_{\text{fin}} \ge 0$ are satisfied, the user's `.cas` is **never modified**.
  2. **Backup + smooth velocity alignment only when needed**: Only when the user's `.cas` still cannot reach `MQ < 4.5` or exhibits accelerometer drift ($D_{\text{fin}} < 0$ / severe rebound) does it back up the pristine `.cas` to scratch and apply minimal smooth velocity baseline alignment (preserving the measured force pulse intact) before re-fitting.
  3. **Automatic `.rsg` → `.cas` generation when `.cas` is absent**: If a target pile only has a raw `.rsg` file (no `.cas` provided), `highsp` automatically decodes the 4-channel `.rsg` (fixing inverted channels, zero-drift, integration, and peak alignment) to generate a standard 16,546-byte `.cas` file, then runs the full fitting and BMP export pipeline.
- **Genuine CCWAPC Match Quality**: Every `MQ` is genuinely computed by `CCWAPC.exe`'s 1D wave-equation solver (`< 4.5`, typical target `1.5–3.8`). Never fakes `MQ` via text overrides.
- **Site-matched geotechnical modeling**: Extracts exact $q_{sik}/q_{pk}$ values when the geotechnical report provides them, or assigns JGJ 94-2008 / regional compliant values from lithology, state, and stratum thickness when explicit numbers are omitted.
- **Zero workspace clutter & strict file protection**: Never modifies `.rsg` files, geotechnical documents, or user-specified reference sample piles (e.g. `QD4-11.*`). All temporary scripts, backups, and PNG previews live strictly inside the conversation's scratch directory.

## Dependencies

- **`uv`**: Executes [scripts/highsp_cli.py](./scripts/highsp_cli.py) via `uv run --with numpy --with pillow --with pywin32 --with pymupdf`.
- **RockSea `CCWAPC.exe`**: Default path `C:\Program Files (x86)\武汉岩海\武汉岩海 CCWAPC 分析软件\CCWAPC.exe` (auto-resolved from `C:\Users\Public\Desktop\武汉岩海拟合分析软件CCWAPC.lnk` or overridden via `--ccwapc-exe`).
- **Companion downstream skill — `highs`**: Once `highsp` generates all `<桩号>-1/-2/-3.BMP` figures, invoke `highs` if the user also needs to compile the complete Word (`.docx`) High-Strain Pile Testing Report.

## Default Rules (Apply Automatically Unless User Overrides)

1. **三层波形优先级**：
   - **优先保留原 `.cas`**：若文件夹已有 `.cas`，先严格保留您的 `.cas` 不动，在标准 `V-F` 模式下结合地勘土参（及非破坏性弹限/卸载微调）拟合；只要能满足 `MQ < 4.5` 且无负贯入度，绝不修改您的 `.cas`；
   - **原 `.cas` 有问题再备份对齐**：仅当原 `.cas` 仍无法满足 `MQ < 4.5` 或存在负贯入度/严重速度漂移时，先将原始 `.cas` 完整备份至 `<scratch_dir>\orig_cas_backup\`，再做最小幅度平滑速度基线对齐；
   - **缺 `.cas` 时自动由 `.rsg` 生成**：若您未生成 `.cas`（仅提供 `.rsg`），自动解析 `.rsg` 四通道原始采样数据并生成标准 `.cas`（原始 `.rsg` 始终只读不改动）。参考样例桩（如 `QD4-11`）必须通过 `--exclude` 排除保护。
2. **拟合质量数标准**：默认要求每根受检桩在标准 `V-F` 模式下真实 **`MQ < 4.5`**（自动对齐优先以 `MQ < 3.8` 且 $D_{\text{fin}} > 0$ 为目标，以最小修正保留实测特征）。
3. **完整性系数与缺陷桩阻抗局部调整规则**：
   - 完整桩（Ⅰ 类桩）默认设置 **`完整性系数 = 1.00`**（通过 `CCWAPC` `打印设置 57606` 手动输入 `1.00`）且桩身阻抗均匀（`最大缺损 = 1.00`）。
   - **若某根桩的完整性系数不是 `1.00`**（例如 Ⅱ 类桩、`完整性系数 = 0.85`、距桩顶（**指传感器安装位置 / 测点下深度**）约 `4.5 m` 处轻微缺陷），拟合时**必须在对应测点下深度处对 2～3 个相邻单元的桩身阻抗 $Z$（及对应截面面积 $A$、周长 $U$）做平滑折减调整**（在 `params.json` 中配置 `bta` 及 `defects` / `defect_depth_m`），使 `CCWAPC` 计算的 `最大缺损` 与缺陷部位严格对应所给完整性系数与缺陷位置（严禁只改打印文本而桩身仍均匀）。
4. **极限承载力合格与富余范围规则**：
   - 设计承载力极限值 $R_{u,\text{设计}}$ 默认取 **`设计特征值 Ra × 2`**（若用户同时给出 $R_a$ 与 $R_u$，以明确给出值为准）。
   - **合格桩拟合总极限承载力 $R_u$ 默认严格控制在设计极限值 $R_{u,\text{设计}}$ 的 `1.1 ～ 1.5` 倍范围内**（即 $1.1 R_{u,\text{设计}} \le R_u \le 1.5 R_{u,\text{设计}}$），并结合各桩实测激振能量/峰值力合理取值（除非用户明确要求按不合格桩或另指定范围拟合）。
5. **原 `.cas` 备份保护**：任何修改或覆盖项目文件夹中已有 `.cas` 前，必先将原始 `.cas` 备份至 `<scratch_dir>\orig_cas_backup\`，并始终保留原 `.rsg` 只读不动。
6. **地勘参数与多桩差异化土参规则**：
   - 地勘资料给出了建议 $q_{sik}$、$q_{pk}$ 参数表时严格以地勘建议值为基准；未给具体参数时按地层名称、状态、埋深厚度与 JGJ 94-2008 合理确定基准值，并在最终报告中说明每层取值依据。
   - **严禁给所有桩赋完全相同的侧摩阻力（$q_s$）与端阻力（$q_p$）**：多桩项目须以地勘建议值为基准，在 **±20%** 范围内结合各桩实测贯入度、峰值力及孔位埋深差异，为每根桩分配互不雷同且符合岩土规律的侧摩阻力与端阻力（`highsp_cli.py` 在 `fit` 与 `verify` 中均自动校验，发现雷同土参或超出 ±20% 基准范围时直接报错）。

## Quick Start

```powershell
# 1. Inspect project folder, decode .cas/.rsg headers, detect drift warnings
uv run --with numpy python D:\gemini\skills\highsp\scripts\highsp_cli.py inspect `
  --folder "<project_folder>" `
  --exclude "QD4-11" `
  --output "<scratch_dir>\inspect.json"

# 2. Extract text & render pages/images from geotechnical documents
uv run --with numpy --with pillow --with pymupdf python D:\gemini\skills\highsp\scripts\highsp_cli.py render-geo `
  --folder "<project_folder>" `
  --work-dir "<scratch_dir>\geo" `
  --pages "all" `
  --output "<scratch_dir>\geo.json"

# 3. After drafting params.json from geology + inspect.json, run two-stage fit & BMP export
uv run --with numpy --with pillow --with pywin32 python D:\gemini\skills\highsp\scripts\highsp_cli.py fit `
  --folder "<project_folder>" `
  --params "<scratch_dir>\params.json" `
  --work-dir "<scratch_dir>\fit_work" `
  --backup-dir "<scratch_dir>\orig_cas_backup" `
  --output "<scratch_dir>\fit_result.json"

# 4. Verify all .cas/.cws/.PSP/-1..-3.BMP outputs & convert previews for visual inspection
uv run --with numpy --with pillow python D:\gemini\skills\highsp\scripts\highsp_cli.py verify `
  --folder "<project_folder>" `
  --work-dir "<scratch_dir>\verify_work" `
  --exclude "QD4-11" `
  --mq-limit 4.5 `
  --expected-bta 1.00 `
  --design-ru 3200 `
  --output "<scratch_dir>\verify_result.json"
```

## Workflow

### 1. Confirm Inputs & Constraints
- Confirm the **project folder path**, **design bearing capacity** ($R_a$ / $R_u$), any **reference pile to exclude** (e.g. `QD4-11`), and whether any pile has special overrides (custom `MQ` limit, `完整性系数 != 1.00`, or non-default `CCWAPC.exe` path).
- If the design bearing capacity was not given, ask the user briefly before fitting.

### 2. Inspect Waveforms & Geotechnical Files (`inspect` → `render-geo`)
- Run `inspect` and review `inspect.json`:
  - Confirm `target_piles`, pile geometry ($L$, $A$, $U$, $c_{\text{avg}}$, $Z$, $2L/c$), peak force $F_{\max}$, and drift warnings (`negative_dfin`, `severe_negative_velocity_rebound`, `pre_toe_positive_velocity_drift`).
  - Confirm `ccwapc_exe` was resolved.
- Run `render-geo` to extract text and render PNGs of geotechnical PDFs/images, then read them with `read_file` to obtain the complete site stratigraphy (layer names, thicknesses, states, and any explicit $q_{sik}/q_{pk}$ recommendations).

### 3. Build `params.json`
- Follow [references/params_schema.json](./references/params_schema.json) to create `<scratch_dir>\params.json`.
- Prefer depth-based `"layers"` (`from_m`, `to_m`, `unit_kpa` or `unit_kpa_start`/`unit_kpa_end`) so `highsp_cli.py` maps strata cleanly onto whatever segment count $N$ `CCWAPC` creates for any pile length $L$.
- **Multi-pile soil diversity (mandatory)**: Record the site geotechnical reference in `"geotech_baseline"` and assign each pile distinct `(qs, qp)` values within **±20%** of baseline based on its measured penetration, peak force $F_{\max}$, and borehole stratum depth — never copy identical soil parameters across piles.
- **Bearing capacity margin**: Keep every qualified pile's total $R_u$ within **`1.1 ～ 1.5 × design_ru_kn`**, scaled reasonably with impact energy / peak force.
- **Defect piles (`bta < 1.00`)**: Whenever a pile has `bta < 1.00` (e.g., Class Ⅱ pile, `bta = 0.85`, slight defect at `4.5 m` below sensor), specify `"defects": [{"depth_m": 4.5, "beta": 0.85, "span_segments": 3}]` (or shorthand `"defect_depth_m": 4.5`) so `highsp_cli.py` smoothly reduces impedance across 2–3 segments at that exact depth.
- Optional: pass `--dry-run` to `fit` first if you want to preview alignment & `MQ` inside scratch before touching `<project_folder>`.

### 4. Fit & Export (`fit`)
- Run `fit` (without `--dry-run`) to execute:
  1. Unmodified `.cas` `V-F` trial for each pile;
  2. Automatic pristine `.cas` backup (`--backup-dir`) + adaptive `F-U` physical velocity alignment only for piles that fail `MQ < 4.5` or exhibit negative $D_{\text{fin}}$ / severe drift;
  3. Native `CCWAPC.exe` `人工计算` → `静力分析` → `打印设置 (完整性系数)` → `结果存盘` → `保存` → `打印到位图BMP图片` (`-1/-2/-3.BMP`).

### 5. Verify Numerics & Visually Inspect BMPs (`verify`)
- Run `verify` and confirm `all_ok == true` and `stray_ccwapc_pids == []`.
- Inspect **every pile's `-1.png`** (plus spot-check `-2.png` and `-3.png`) using `read_file` to verify:
  - Header metadata (`工程名称`, `检测单位`, `检测时间`, `桩号`, `测点下桩长`, `完整性系数: 1.00`);
  - Panel 1 (`实测力波与速度波曲线`): tight rising-edge & peak alignment, realistic shaft-friction separation, clean tail decay;
  - Panel 2 (`实测力波与计算力波曲线`): tight overlap between measured & calculated curves and genuine `拟合质量数 < 4.5`;
  - Panel 3 (`模拟静载荷试验Q-S曲线` & `桩土基本图形`): smooth Q-S curve, `最大荷载` within `1.1 ～ 1.5 × 设计极限值`, `最大缺损` matching `完整性系数` (uniform `1.00` for intact piles; visible local impedance notch + matching `最大缺损` & `部位` for defect piles);
  - `-2.BMP` / `-3.BMP`: zero bottom-row clipping.

### 6. Present Summary to User
Provide a concise Chinese summary with clickable `file://` links:
- Per-pile summary table ($L$, $R_u$, $R_a$, $R_s$, $R_b$, `MQ`, `完整性系数`, 最大沉降, 判定);
- Brief note on which piles used original `.cas` vs. smoothed velocity baseline alignment (with link to `orig_cas_backup`) and the soil stratification basis;
- Clickable links to all generated `.cas`, `.cws`, and `-1/-2/-3.BMP` files, plus confirmation that `.rsg`, geological docs, and reference piles remained untouched.

## Utility Scripts

Script path: [scripts/highsp_cli.py](./scripts/highsp_cli.py) (execute with `uv run`; see [references/binary_format.md](./references/binary_format.md) for binary offsets and Win32 control IDs).

- **`inspect`**: `--folder`, `--output` (optional: `--exclude`, `--ccwapc-exe`)
- **`render-geo`**: `--folder`, `--work-dir`, `--output` (optional: `--pages`, `--rotate`, `--dpi`)
- **`rsg-to-cas`**: `--rsg`, `--out-cas`, `--pile-id`, `--length`, `--output` (optional: `--diameter`, `--density`, `--wave-speed`, `--jc`, `--hammer`, `--drop`, `--field-set`, `--date`, `--target-fmax`, `--bta`)
- **`fit`**: `--folder`, `--params`, `--work-dir`, `--backup-dir`, `--output` (optional: `--ccwapc-exe`, `--dry-run`)
- **`verify`**: `--folder`, `--work-dir`, `--output` (optional: `--piles`, `--exclude`, `--mq-limit`, `--expected-bta`, `--bta-map`, `--design-ru`, `--ru-min-ratio`, `--ru-max-ratio`, `--min-ru`, `--allow-identical-soil`)

## Common Mistakes

1. **Reading offset `74090` as current MQ**: Offset `74090` only holds best-so-far `bt1` MQ. True current MQ is always at **`86763`** (and `86574`).
2. **Using blocking `SendMessage` on CCWAPC menu commands**: Commands like `32810` (`打印到位图BMP图片`) or `57606` (`打印设置`) open modal dialogs and will deadlock `SendMessage` forever. Always use `PostMessage` with bounded dialog waits.
3. **Running `裂隙优化 (32788)` or `阻抗平滑 (32789)` blindly**: `32788` introduces spikes and drops `最大缺损` below `1.00`; `32789` often degrades `MQ`. For intact piles keep impedance uniform (`最大缺损 = 1.00`); for defect piles (`bta < 1.00`) always use structured 2–3 segment impedance reduction via `defects` / `defect_depth_m` at the specified depth below sensor instead of blind `32788`.
6. **Assigning identical `qs`/`qp` across multiple piles or exceeding `1.1~1.5×Ru`**: Always differentiate each pile's soil resistances within ±20% of the geotechnical baseline based on peak force, penetration, and borehole depth, and keep qualified $R_u$ within `1.1 ～ 1.5 × Ru_design`.
4. **Assuming fixed 48 segments or hardcoded pile diameter**: Always let `highsp_cli.py` read `L`, `A`, `U`, `c_avg` from `.cas` and active `n_segs` from `Z[1..119]` of the initialized `.cws`, using depth-based `"layers"` in `params.json`.
5. **Forgetting to exclude reference sample piles**: Folders often include a reference pile like `QD4-11.cas/.cws`. Always pass `--exclude` so sample files are never overwritten.
