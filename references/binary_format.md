# RockSea `.cas` / `.cws` / `.rsg` Binary Formats & CCWAPC Win32 Reference

## 1. `.cas` Binary Layout (16,546 bytes, little-endian)

| Offset | Type | Field | Notes |
| :--- | :--- | :--- | :--- |
| `0..16` | `char[16]` | Test date string | e.g. `2026-11-20` (NUL-padded) |
| `16..32` | `char[16]` | Pile ID string | GBK/ASCII, NUL-padded |
| `32..36` | `float32` | `dt` | Sampling interval in microseconds ($\mu\text{s}$, e.g. `96.0`) |
| `36..52` | `4 x float32` | ADC full-scale | Typically `[6553.5, 6553.5, 6553.5, 6553.5]` |
| `52..56` | `2 x uint16` | `[pk_idx, toe_idx]` | Peak sample index and $2L/c$ toe reflection index |
| `56..72` | `4 x float32` | Sensor sensitivities | `[A1, A2, eps1, eps2]` sensitivities from `.rsg` channel headers |
| `72..124` | `13 x float32` | Pile & test metadata | `[density (kg/m^3), c_nom (km/s), area (m^2), L (m), L_emb (m), c_avg (km/s), area_toe (m^2), perim (m), emod (kPa), Jc, hammer (T), drop (m), field_set (mm)]` |
| `124..16508` | `4 x 1024 float32` | Waveform channels | `ch0 = -F(t)`, `ch1 = -ZV(t)`, `ch2 = -Wd(t) = (ch0+ch1)/2`, `ch3 = -Wu(t) = (ch0-ch1)/2` (all in kN, sign-inverted) |
| `16508..16544` | `9 x float32` | Summary tail | `[Dfin (mm), DMX (um), RMX (kN), Fmax (kN), Vmax (mm/s), BTA, max_comp_stress, max_tens_stress, RSP (kN)]` |

Derived quantities:
- Pile impedance: $Z = \rho \cdot c_{\text{avg}} \cdot A$ (with $\rho$ in $\text{kg/m}^3$, $c_{\text{avg}}$ in $\text{km/s}$, $A$ in $\text{m}^2$, giving $Z$ in $\text{kN}\cdot\text{s/m}$).
- Wave return time: $2L/c = 2 \cdot L / c_{\text{avg}}$ ($\text{ms}$).
- Velocity: $V(t) = ZV(t) / Z$ ($\text{m/s}$); displacement: $u(t) = \int V(t)\,dt \times 1000$ ($\text{mm}$).

---

## 2. `.cws` Binary Layout (86,811 bytes, little-endian)

| Offset | Type | Field | Notes |
| :--- | :--- | :--- | :--- |
| `380..4476` | `1024 x float32` | `F_meas` (kN) | Positive peak |
| `4476..8572` | `1024 x float32` | `V_meas` (m/s) | |
| `8572..12668` | `1024 x float32` | `Wd_meas` (kN) | |
| `12668..16764` | `1024 x float32` | `Wu_meas` (kN) | |
| `16772` | `float32` | `RDsw` (kN) | Total static bearing capacity ($R_s + R_b$) |
| `16808..20904` | `1024 x float32` | `ZV_meas` (kN) | Positive peak |
| `20904..25000` | `1024 x float32` | `F_meas` (kN) | Positive peak |
| `33230..` | `float32[]` | Measured curve resampled at `dt_seg` | `V-F`: `F_meas`; `F-U`: `ZV_meas` |
| `41426..` | `float32[]` | Calculated curve resampled at `dt_seg` | `V-F`: `F_calc`; `F-U`: `ZV_calc` |
| `70238` | `120 x float32` | `Z[0..119]` | Active segment count $N = \text{count}(Z > 1.0) - 2$; segments are `[1..N]` (`70242 + 4*i`) |
| `70718` | `120 x float32` | `area[0..119]` | |
| `71198` | `120 x float32` | `emod[0..119]` | |
| `71678` | `120 x float32` | `circ[0..119]` | |
| `72158` & `72638` | `120 x float32` | `smith_damp[0..119]` | Write `[1..N]` at `72162 + 4*i` and `72642 + 4*i`, plus `[0]` at `72158` |
| `73118` | `120 x float32` | `unit_kpa[0..119]` | Unit shaft resistance $q_s$ (kPa), `[1..N]` at `73122 + 4*i` |
| `73598` | `120 x float32` | `quake[0..119]` | Shaft quake (mm), `[1..N]` at `73602 + 4*i`, plus `[0]` at `73598` |
| `74078` | `float32` | `tip_kpa` | Unit toe resistance $q_p$ (kPa) |
| `74082` | `float32` | `PLug` | Soil plug factor |
| `74090` | `float32` | Best-so-far `bt1` MQ | **Do NOT use as current MQ!** |
| `74102` / `74106` | `float32` | `SKdp` / `STdp` | Shaft / toe damping exponent (usually `0.0`) |
| `74118` / `74122` | `float32` | `CSkn` / `CToe` | Case / unloading shaft & toe parameters |
| `74126` | `float32` | `UNld` | Unloading level |
| `74138` / `74142` | `float32` | `LSkn` / `LToe` | Shaft / toe reload level |
| `74182` / `74186` | `float32` | `QToe` / `SToe` | Toe quake (mm) / Toe Smith damping (s/m) |
| `74190` | `float32` | `TGap` | Toe gap (`0.0`) |
| `86574` & `86763` | `float32` | **TRUE CURRENT MQ** | Always read `86763` after `人工计算` + `保存` |
| `86726` | `uint8` | Fitting mode flag | `1 = V-F`, `2 = F-U`, `3 = Wd-Wu` (in saved `.cws`) |
| `len - 8` (`86803`) | `float32` | `BTA` | Integrity coefficient saved via `打印设置` |
| `len - 4` (`86807`) | `float32` | Pile top `Z` | |

---

## 3. `.rsg` Binary Layout (17,360 bytes, reference only)

- Bytes `0..720`: Header (contains pile info, date, sensor calibration, field set `贯入度`).
- Bytes `720..17360`: 4 channels of `4,160` bytes each (`64`-byte channel header + `1024 x int32` samples for A1, A2, ε1, ε2).
- `highsp` treats `.rsg` files strictly as **read-only reference** for cross-checking channel polarity, blow counts, and field set.

---

## 4. CCWAPC Win32 Automation Reference

- Default executable: `C:\Program Files (x86)\武汉岩海\武汉岩海 CCWAPC 分析软件\CCWAPC.exe`
- Main window class: `RockSeaDynamic`
- Modal dialogs / message boxes class: `#32770`
- **Critical rule**: ALWAYS use `PostMessage(hwnd, WM_COMMAND, cmd_id, 0)` (NEVER blocking `SendMessage`) for any command that may show a modal dialog or messagebox.

| Menu Command ID | Function | Notes |
| :---: | :--- | :--- |
| `32774` | 全局参量调整 | `ComboBox 1013` (`CBS_DROPDOWN`, child `Edit 1001`) = `['V-F', 'F-U', 'Wd-Wu']`; `Edit 1008` = `Dfin`; `Button 1` = OK |
| `32776` | 人工计算 | Runs forward wave-equation calculation & updates true MQ |
| `32781` | 静力分析 | Computes simulated static Q-S curve for `-1.BMP` |
| `32782` | 结果存盘 | Writes `tmp\<pile>.PSP` |
| `32817` | 保存 | Saves `<pile>.cws` |
| `32810` | 打印到位图BMP图片 | Exports `<pile>-1.BMP`, `-2.BMP`, `-3.BMP` and shows completion messagebox |
| `57606` | 打印设置 | `ComboBox 1094` = idx `2` (`手动输入`), `Edit 1059` = `"1.00"` (BTA), `Button 1` = OK |
| `32819` | 修改工程名称 | Updates project title printed at top of BMPs |
