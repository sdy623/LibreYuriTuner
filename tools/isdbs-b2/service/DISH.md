# LibreYuriTuner · 寻星与墙口诊断 / Dish alignment and wall IF

**自备天线和 LNB 选 `dish`，固定 BS-IF 接口选 `wall`。** 只判断进入接收机的信号能否稳定解调。只有自己能调整天线、且信号确实来自该天线时，才选 `dish`。几何计算离线可用；仪表只读 [Receiver Service v1](README.md) 的 `STATUS`，不占用调谐权、不扫台，也不控制馈电。

**Provide your own satellite dish and compatible LNB.** Use `dish` when aligning your antenna. For a fixed BS-IF feed, `wall` evaluates reception only. Geometry is offline; the meter observes an existing session without tuning, scanning or powering the LNB.

## 1 · 看正在接收的节目 / Watch an existing reception

在运行接收服务的主机或已配置本地转发的 Notebook 中，从第二条只读连接观察。已有 Python 会话时，也可以只运行 `meter.update(tv.status())`。如果服务处于空闲状态，先在原控制端选择节目。停播后仪表不会自行重调。

In a Notebook on the service host or via local forwarding, use a separate observer. If you already have a Python session, simply display `meter.update(tv.status())`. The owner must select a service first. The observer never retunes after a stop.

```python
from yurituner import dish, lab

lab.refresh(lab.watch(source="wall", count=20, interval=0.5))
```

自己处理状态快照时，每轮实验只创建一次仪表。 / For custom analysis, keep one meter across calls:

```python
meter = dish.PeakMeter(source="wall")
```

```python
meter.update(tv.status())  # 在已有会话中重复本格 / Repeat this cell in an existing session
```

**读数顺序 / How to read the meter**

1. **Lock → Δ TS**：先确认锁定且所选 TS 连续增长。无效、过期或空闲时显示「—」，不是 0；`mock` 是回放。 / Look for lock and increasing packets on the selected TS. A dash is unknown, not zero. A mock session is replay, not RF.
2. **Δ RS、TMCC、D/E → Δ CC、TEI**：前四项来自 [FPGA 本轮计数](telemetry.hpp)，可能涵盖其他 TS；后两项来自 [所选 TS 的包头](mux.hpp)。D = FIFO + TS 丢弃，E = TS + 格式错误。不要相加推算丢包。 / FPGA counters and selected-TS header errors have different scopes. Never sum them as a loss count.
3. **RS 纠正 / Corrected ppm**：所选 TS 本区间带纠正标签的包数 ÷ 新增包数 × 10⁶。比较相近包量下多个区间；这是纠正包比例，不是 BER。 / Compare similar packet windows. This is a corrected-packet fraction, not BER.
4. **RSSI → Δ peak**：驱动常以正数呈现衰减量，仪表统一显示 `-abs(rssi_db)`，越接近零越强。仅 `dish` 在同一会话、已锁、有新包、上列错误增量全零且有有效 RSSI 时记录峰值。−3 dB 表示比该参考低 3 dB。**RSSI 不是 C/N、MER 或 dBm**；噪声和干扰也会抬高 RSSI。 / A direct dish holds the strongest valid relative reading among locked, packet-producing intervals without the listed errors. Noise can raise RSSI too. See [ADI Linux driver](https://developer.analog.com/docs/linux/drivers/iio-transceiver/ad9361/) and [UG-570 p. 51](https://www.analog.com/media/en/technical-documentation/user-guides/ad9361.pdf#page=51).

默认要求快照年龄 ≤ 1000 ms。重复的 FPGA 时钟读数不刷新峰值；换会话、IF、TS_ID、epoch、计数回退、采样歧义变化、失锁或过期时重新建立参考。更换线缆、衰减器或增益配置后调用 `meter.reset()`。断开时旧输出是历史快照，不是持续测量。

By default, samples older than 1 s are rejected. Repeated hardware ticks cannot refresh the peak. Changed sessions, IF, TS_ID, epoch, counter regression, gap count, loss of lock or stale data invalidate the reference. Call `meter.reset()` after changing the RF path. A disconnected Notebook retains a historical display.

## 2 · 直连天线怎么对准 / Point a direct dish

```python
aim = dish.pointing(35.68, 139.76, 110.0, height_m=40)
aim   # Notebook: compass and elevation / 罗盘与仰角
```

东京示例：真北顺时针 **224.46°**，几何仰角 **38.02°**，斜距 **37,930 km**。把前两个数改为自己的 WGS84 纬度、经度（北、东为正），第三个数是地球静止卫星的轨位经度。高度是椭球高（−1,000 至 10,000 m）。如用磁罗盘，另传当地、当期 `declination_deg`，东偏为正；磁方位 = 真方位 − 磁偏角。没有输入磁偏角就不显示磁方位。

Tokyo example: **224.46° true**, **38.02° elevation**, **37,930 km**. Replace the WGS84 latitude, longitude (north/east positive), GEO longitude and ellipsoidal height. Supply a local, date-appropriate east-positive `declination_deg` for a magnetic bearing. No declination means no compass correction.

- `visible` 只表示高于当地水平面，不计建筑、地形、折射、波束覆盖或雨衰。用天线支架的仰角标尺，不以偏馈盘盘面倾角代替。 / Visibility is geometric only. Use the manufacturer's elevation scale, not the face angle of an offset reflector.
- 日本 BS 右旋示例须匹配圆极化馈源；不要套用线极化的 skew 角。用 [BS-1 参数示例](https://www.maspro.co.jp/pdfview/manual_pdf/5261.pdf#page=42) 核对本振：`dish.if_hz(11_727_480_000, 10_678_000_000)` → `1_049_480_000` Hz。墙口已是 IF 时不要再减本振。高侧本振会翻转频谱；这里只算差频绝对值。 / Match the circular feed to the carrier. No linear skew is inferred. Do not downconvert an existing wall IF twice. A high-side LO inverts the spectrum; the helper computes frequency only.
- 依照[厂家对准方法](https://faq.maspro.co.jp/BS%E3%83%BB110%C2%B0CS%E3%81%8C%E6%98%A0%E3%82%89%E3%81%AA%E3%81%84%E3%81%AE%E3%81%A7%E3%81%99%E3%81%8C%E3%80%81%E3%82%A2%E3%83%B3%E3%83%86%E3%83%8A%E3%81%AF%E3%81%A9%E3%81%AE%E3%82%88%E3%81%86%E3%81%AB%E8%AA%BF%E6%95%B4%E3%81%99%E3%82%8C%E3%81%B0%E3%82%88%E3%81%84%E3%81%A7%E3%81%99%E3%81%8B%EF%BC%9F-695287d48f69aedc768623b4)，先定仰角，左右小步调整，每次等几秒，再微调仰角。确认 TS_ID 和目标节目后比较多个区间的纠正率与峰值。若持续失锁，v1 会结束会话，需由原控制端重新选择。 / Adjust one axis at a time, pausing for the reading to settle. Verify the intended TS_ID and service, then compare several intervals. A sustained unlock ends the v1 session; reselect explicitly on the owner.

## 3 · 预测与测量分开 / Prediction versus measurement

```python
aim.free_space_loss_db(11_727_480_000)          # 205.41 dB
aim.free_space_field_dbuv_m(eirp_dbw=50)      # 33.19 dBµV/m
```

**模型 / Model.** 50 dBW 是演示假设，不是实测卫星参数。使用面向本站的载波 EIRP、下行 RF 和斜距。按 [ITU-R P.525-5](https://www.itu.int/dms_pubrec/itu-r/rec/p/R-REC-P.525-5-202411-I%21%21PDF-E.pdf) 计算理想自由空间损耗和总矢量 RMS 场强：`E = √(30 × EIRP_W) / distance_m` V/m。圆极化时，单个线极化分量比总值低约 3.01 dB。 / The 50 dBW directional carrier EIRP is hypothetical. Use RF, not IF. The free-space estimate is vector RMS; either linear component of an ideal circular wave is 3.01 dB lower.

```python
dish.dbuv(-50, ohms=75)                        # 58.75 dBµV
dish.field_dbuv_m(-50, ohms=75, antenna_factor_db_m=40,
                  loss_db=2, gain_db=0)         # 100.75 dBµV/m
```

**独立校准示例 / Separate calibration example.** 这里的 −50 dBm 是经校准的匹配负载功率，不是上面的卫星预测或原始 RSSI。选真实的 50/75 Ω 测量平面，明确测量带宽、频率、极化和负载；按 [ADI 换算](https://www.analog.com/en/resources/technical-articles/2022/07/16/07/23/guide-to-rf-tuners-and-dbm-to-dbuv-conversion.html) 得到 RMS 端电压。再加同一参考平面的天线因子和损耗，减已知增益。若天线系数已包含线损或放大，不要重复计入。**未知有线分配或 LNB 链路不能反推出空中场强。** / Start from calibrated power into the stated load at the actual frequency, polarization and bandwidth. Add antenna factor and losses, subtract gains, without double-counting. Unknown distribution or conversion gains preclude recovering incident field strength.

## 4 · 离线验证 / Offline checks

```bash
python -B tools/isdbs-b2/service/test_dish.py -v
```

**VERIFIED · offline.** [WGS84](https://earth-info.nga.mil/?action=wgs84&dir=wgs84) 地面点与理想半径 42,164 km 的静止卫星取差，再按 [ESA ECEF → ENU](https://gssc.esa.int/navipedia/index.php/Transformations_between_ECEF_and_ENU_coordinates) 投影。札幌、东京、那霸三点的方位和仰角与 [MASPRO 第 5 页](https://www.maspro.co.jp/doc/man/m_bc100rlck.pdf#page=5) 城市表均相差不到 0.2°。测例还覆盖模拟 STATUS 增量、错误、失锁、过期与归档中残留 flags=3 的空闲状态。 / Three city checks agree with the manufacturer to within 0.2°. Meter tests use synthetic snapshots plus an optional archived idle STATUS.

**PENDING · field.** 直连天线调试、实际 RSSI 方向和动态范围、接收链分频点电平校准、实地场强比对。 / Direct-dish operation, actual RSSI polarity and response, per-frequency level calibration and comparison with a field meter remain unverified.
