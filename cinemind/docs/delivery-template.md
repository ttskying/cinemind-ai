# 交付报告模板（收敛版 §15.1）

> 每次交付必须附带本模板生成的报告。任一交付红线触发即不可交付（§15.2）。

```markdown
## 交付报告｜项目：{project_id}｜{date}

### 需求覆盖
✔ R01 {要求} —— 已绑定资产（L1 PASS）
✔ R04 {要求} —— 已声明（L1 PASS）
✘ R06 {要求} —— 初版遗漏，已修复（第2轮 PASS）

### 校验结论（四态，废除百分制）
[PASS]    {项}（L1）
[PASS]    {项}（L1）
[FAIL]    {项}（L2）—— 阻断
[RISK]    {项}（L2）—— 交付必须标注
[UNKNOWN] {项}（L3待验证）—— 不得宣称已实现

### 本次修改范围
changed: {fields}
unchanged_verified: {protected_fields}

### 诚实声明
本报告为方案级校验通过。实际视频效果需生成后经 L3 媒体验证确认。
```

## 交付红线（任一触发即不可交付）

- [ ] L1 存在任何 FAIL
- [ ] 锁定事实被修改
- [ ] 硬性需求有遗漏
- [ ] 无证据却宣称"已验证/无卡顿/100%一致"
- [ ] 修改范围超出用户指定
- [ ] 模型不支持的参数被静默丢弃

## 使用方式

`verify/report.py:DeliveryReport` 提供 `add()` / `render()` / `deliverable` 属性，
程序自动判定红线（`has_fail` → `deliverable=False`）。
