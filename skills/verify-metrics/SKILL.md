---
name: verify-metrics
description: 在生成 SQL 之前查询已定义的业务指标计算口径，确保查询逻辑与标准定义一致。
allowed-tools: list_tables describe_table query_data
---

# 指标验证（Verify Metrics）

当用户提出涉及业务指标的查询时，**必须在生成 SQL 之前**激活本 skill，核对指标的标准定义和计算口径。禁止凭猜测编写 SQL。

## 触发条件

当用户问题涉及以下任何指标或其近义词时，激活本 skill：
- 收入、交易额、交易量
- 逾期率、违约率、违约概率
- 客户数、活跃客户
- 信用评分、信用利用率
- 负债收入比（DTI）
- 欺诈率、高风险用户数
- 产品转化率、互动率
- 还款金额、还款率

## 指标定义

### 1. 总交易额（Total Transaction Amount）

| 属性 | 说明 |
|------|------|
| 数据源表 | `transaction_history` |
| 计算公式 | `SUM(amount)` |
| 过滤条件 | 无默认过滤；按需加 `transaction_datetime` 时间范围 |
| 粒度 | 可按 `customer_id`、`category`、`merchant_name`、日/月/年聚合 |
| 注意事项 | 包含所有 `transaction_type`（Purchase、Refund 等），如需净额需排除 Refund |

### 2. 交易笔数（Transaction Count）

| 属性 | 说明 |
|------|------|
| 数据源表 | `transaction_history` |
| 计算公式 | `COUNT(transaction_id)` |
| 过滤条件 | 同总交易额 |
| 粒度 | 同总交易额 |

### 3. 欺诈率（Fraud Rate）

| 属性 | 说明 |
|------|------|
| 数据源表 | `transaction_history` |
| 计算公式 | `COUNT(CASE WHEN fraud_flag = 'fraud' THEN 1 END) * 1.0 / COUNT(transaction_id)` |
| 过滤条件 | `fraud_flag` 取值为 `'fraud'` 或 `'no_fraud'` |
| 粒度 | 可按 `category`、`merchant_name`、时间聚合 |
| 注意事项 | 结果为比率（0~1），展示时乘以 100 转为百分比 |

### 4. 客户数（Customer Count）

| 属性 | 说明 |
|------|------|
| 数据源表 | `customer_table` |
| 计算公式 | `COUNT(DISTINCT customer_id)` |
| 过滤条件 | 按需用 `country`、`state`、`employment_status` 过滤 |

### 5. 高风险用户数（High-Risk Customer Count）

| 属性 | 说明 |
|------|------|
| 数据源表 | `customer_table` LEFT JOIN `transaction_history` |
| 计算公式 | `COUNT(DISTINCT customer_id)` |
| 过滤条件 | `customer_table.risk_tolerance = 'High' OR transaction_history.fraud_flag = 'fraud'` |
| 关联方式 | `customer_table.customer_id = transaction_history.customer_id` |
| 粒度 | 可按 `country`、`state`、`category`、时间聚合 |
| 注意事项 | 满足任一条件即计入（高风险偏好或有欺诈交易记录），对 customer_id 去重 |

### 6. 平均信用评分（Average Credit Score）

| 属性 | 说明 |
|------|------|
| 数据源表 | `customer_table` |
| 计算公式 | `AVG(credit_score)` |
| 粒度 | 可按 `country`、`state`、`risk_tolerance`、`employment_status` 聚合 |

### 7. 平均信用利用率（Average Credit Utilization）

| 属性 | 说明 |
|------|------|
| 数据源表 | `customer_table` |
| 计算公式 | `AVG(credit_utilization_ratio)` |
| 注意事项 | 值域 0~1，展示时转为百分比 |

### 8. 平均违约概率（Average Default Probability）

| 属性 | 说明 |
|------|------|
| 数据源表 | `customer_table` |
| 计算公式 | `AVG(default_probability)` |
| 粒度 | 可按 `risk_tolerance`、`employment_status`、信用评分分段聚合 |
| 注意事项 | 值域 0~1；不等同于实际违约率，是模型预估值 |

### 9. 负债收入比（Debt-to-Income Ratio, DTI）

| 属性 | 说明 |
|------|------|
| 数据源表 | `customer_table` |
| 计算公式 | 直接取字段 `debt_to_income_ratio`；聚合时用 `AVG(debt_to_income_ratio)` |
| 注意事项 | 已预计算，无需二次推导 |

### 10. 总负债额（Total Liability）

| 属性 | 说明 |
|------|------|
| 数据源表 | `liability_table` |
| 计算公式 | `SUM(loan_amount)` |
| 粒度 | 可按 `customer_id`、`lender_name` 聚合 |

### 11. 还款总额（Total Payment Amount）

| 属性 | 说明 |
|------|------|
| 数据源表 | `payment_history` |
| 计算公式 | `SUM(amount)` |
| 过滤条件 | 按需用 `payment_datetime` 时间范围、`payment_type`、`category` |
| 粒度 | 可按 `customer_id`、`liability_id`、日/月/年聚合 |

### 12. 产品转化率（Product Conversion Rate）

| 属性 | 说明 |
|------|------|
| 数据源表 | `product_usage` |
| 计算公式 | `COUNT(CASE WHEN conversion_status = 'True' THEN 1 END) * 1.0 / COUNT(*)` |
| 过滤条件 | `conversion_status` 取值为字符串 `'True'` 或 `'False'` |
| 粒度 | 可按 `product_id`、`device_type`、`interaction_type` 聚合 |

### 13. 平均互动时长（Average Engagement Duration）

| 属性 | 说明 |
|------|------|
| 数据源表 | `product_usage` |
| 计算公式 | `AVG(time_spent_seconds)` |
| 粒度 | 可按 `product_id`、`device_type`、`interaction_type` 聚合 |

## 使用流程

1. **识别指标**：从用户问题中识别涉及的指标名称。
2. **查阅定义**：在上方指标定义中找到对应条目，确认数据源表、计算公式、过滤条件。
3. **确认表结构**：用 `describe_table` 验证字段名和类型仍与定义一致。
4. **生成 SQL**：严格按照定义中的公式和过滤条件编写查询。
5. **标注口径**：在回答中明确说明使用了哪个指标定义、时间范围和过滤条件。

## 口径冲突处理

- 如果用户描述的计算方式与标准定义不一致，先说明标准口径，再询问用户是否需要使用自定义口径。
- 如果用户的问题涉及本 skill 未定义的指标，明确告知该指标暂无标准定义，并基于字段语义给出最佳推测，同时标注"非标准口径"。
