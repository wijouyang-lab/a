# A股 Scan / Review 完整覆盖版

本目录是可直接覆盖 `wijouyang-lab/a` `main` 分支工作树的完整版本。

## 本次关键修复

1. `scan_recommendation_history.csv` 纳入 Scan / Review GitHub Actions 持久化提交链路。
2. 修复 Scan 运行后生成文件未被暂存，导致 `git rebase` 报 `You have unstaged changes` 的问题。
3. Review 工作流同步保存推荐历史。
4. 删除 `__pycache__/*.pyc`，并加入 `.gitignore`，防止后续重复提交编译缓存。
5. 保留 A股当前版本的 Tushare K线、D/W/M 周期共振、动态历史规则、新闻时效校验、Review→Scan 风控联动、推荐历史等功能。

## 覆盖方式

将此目录中的文件和 `.github/` 目录覆盖仓库 `main` 对应路径；不要上传 `__pycache__`。

完成覆盖后，建议先运行：

- GitHub Actions → A股盘前扫描
- 成功后再运行 → A股盘后复盘

Scan 成功后应看到类似：

`✅ A股待确认文件和推荐历史已提交`

并且仓库中应持续存在 `scan_recommendation_history.csv`。
