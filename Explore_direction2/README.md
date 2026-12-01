# Explore 方向二 · Option B 错题抽样

[SearchQA 开发集对比报告](results/searchqa_dev/index.html) · [逐题预测、选题记录与预算](results/searchqa_dev/comparison.json)

D 在 SearchQA dev 答对 23/30。相对原版 B 的 24/30，修复 0 题、退化 1 题；相对 C2c 的 23/30，修复 0 题、退化 0 题。三组均使用 11 月 23 日的本机 Qwen3.5-9B Q4_K_M 和相同初始种群。

## 方法

沿用 B 的每轮 20 题训练批次和两份父代输出。当前父代失败、同题同可见上下文的另一父代成功时，该题可进入优先池。用原有固定种子抽最多两题，然后从剩余错题随机补到三题。普通名额也可能碰巧选到优先池里的题。只利用本组、当前轮的成功标记决定抽样资格。两份父代答题均为原运行本来就会产生的调用。

D 直接调用原版 B 的 `BaselineFeedback.build` 生成反馈。日志单独记录优先题、B 在相同父代上的随机重放、实际题目 ID。父代选择、生成算子、幸存者、最终平分规则与缓存逻辑来自同一个冻结协议快照。三个条件均为三轮、每轮最多两个新候选、相同调用和生成 token 上限。参考条件的开发记录复用，不再次计费。

## 复现

以下命令从仓库根目录执行。浏览器可直接打开 HTML，无需服务。仅用标准库从已发布的比较数据重建页面：

```powershell
python Explore_direction2/render.py
python Explore_direction2/test_sampling.py
```

已有本机参考运行的机器可重新执行模型实验。依赖本项目的 qwen3.5 环境、固定 SearchQA 数据、原版模型服务和 `Explore/runs/local/c2c-20261123-searchqa/{shared_init,B,C2c}` 原始记录。实验只做 train/dev。冻结的数据加载器会校验所有划分的完整性；模型开始前立即移除 test。运行器核对协议、模型配置、分词器、数据和初始种群哈希。

```powershell
conda activate qwen3.5
$trial = "Explore_direction2/runs/searchqa-$(Get-Date -Format yyyyMMdd-HHmmss)"
New-Item -ItemType Directory -Path $trial | Out-Null
$owned = -not (Test-Path local_model/state.json)
.\local_model\start.ps1
try {
    (Get-Content local_model/state.json -Raw | ConvertFrom-Json).session | Set-Content "$trial/gpu_session.txt" -Encoding utf8
    python Explore_direction2/run.py --output $trial
    if ($LASTEXITCODE -ne 0) { throw 'SearchQA development run failed' }
} finally {
    if ($owned) { .\local_model\stop.ps1 }
}
python Explore_direction2/report.py --output $trial --report-dir "$trial/report"
```

原始日志保存在本机 `Explore_direction2/runs/searchqa-20261129/`。从原始日志重新生成报告时会重算 dev 分数，按原始 ID、可见上下文及参考答案配对，重放抽样，在每个成功变异的实际请求中核对完整 B 反馈，并验证 test 调用为 0。报告同时展示三轮完整运行与三组都能负担的调用、生成 token 截点。此次未运行 HotpotQA 或固定 test。
