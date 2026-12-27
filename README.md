# 视频复刻四选一 Skill（含 muse-swap 测试路线）

复刻参考视频时，先出四条选择、选定再生成——把方向决定权留给用户，把工程纪律留给流程。

## 四条选择

| 选项 | 含义 | 适合 |
|---|---|---|
| ①完全复刻 | 几乎什么都不变：同人、同背景、同服装、同节拍 | 要原样重演 |
| ②换脸，其余不变 | 直接生成只换脸，先推荐一张图库脸确认 | 短片、单人、快速出片 |
| ③变体 | 换人换背景，保留类型、结构和节拍 | 同类型新版本 |
| ④muse-swap 测试 | 交接包分段 + 换脸关键帧先行 + 最难段试片先行 | 多镜头、长片、多人、验证换脸效果 |

## 核心实测结论

纯交接包直接生成**换不了脸**：原片作编辑源时，模型锚定原主身份，成片与原片几乎无区别。

打通路径是 **muse-swap 管工程 + 关键帧先行锁身份**：

1. inspect 原片，量死规格与切点，拆镜打包（每段提示词 ≤1,000 字符）
2. 抽原片代表帧，图编辑换成目标脸（场景服装全保留），关键帧先确认
3. 最难段试片先行：关键帧（身份标准）+ 原片段（动作参考）+ 参考图，三件一起喂
4. 用户通过后做余段，复用试片拼接，抽帧对拍验收

测试选脸须与原主差异明显（发色/妆感/脸型至少两项不同），否则换没换无法判定。

## 安装与使用

把整个仓库放进你的 Agent 技能目录即可（Muse / Codex / Claude Code / Antigravity 等兼容 Agent Skills 的工具）。交接包工具自带，开箱可复刻：

```bash
# 1. 量原片：规格、联系表、切点候选
python3 scripts/pack.py inspect source.mp4 --out inspect_out

# 2. 按模板写 plan.json（task / preserve / cast / shots / edges / segments / test）
cp templates/plan.example.json plan.json

# 3. 打包交接 ZIP（段提示词、timeline、代表帧、SHA256 校验）
python3 scripts/pack.py build plan.json --out handoff.zip

# 自测
python3 tests/test_pack.py
```

依赖：Python 3 标准库 + ffmpeg/ffprobe。工作流灵感来自 [suoha888/muse-swap](https://github.com/suoha888/muse-swap)（该仓库无 LICENSE）；本仓库的打包工具为原创实现，不含其代码，关键帧先行是实测补上的核心一步。

## License

MIT
