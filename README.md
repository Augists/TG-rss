# Telegram 公开频道 -> RSS（GitHub Actions 零服务器部署）

将 Telegram 公开频道（已预配置 [@Augists](https://t.me/Augists) `Augists新闻精选`）通过 **GitHub Actions** 定时抓取并生成 **RSS 2.0 / Atom 1.0 / OPML / 网页预览**，发布到 `gh-pages` 分支。

在公司网络无法访问 Telegram 或个人服务器、仅能访问 GitHub 的场景下，开箱即用。

## 特性

- **零依赖、零密钥**：纯 Python 3.12 标准库实现，无需安装第三方包，无需 Telegram Bot Token 或 API 密钥，GitHub Actions 单次运行只需几秒。
- **公司网络无障碍看图**：自动将频道头像、消息图片/相册、视频缩略图、链接预览图镜像缓存到 `gh-pages` 分支；`gh-pages` 每次采用单次 orphan 提交，**仓库历史永不膨胀**。
- **自动展开 Telegraph 全文**：像 `Hacker News 摘要` 转发的 `telegra.ph` 长文会自动拉取并内嵌到 RSS 正文里（含文中图片镜像），在公司打不开 `telegra.ph` 也能直接看全文。
- **无更新不推送**：通过内容哈希比对（忽略浏览量变动），没有新帖子时不触发无意义的 Pages 重建。
- **双路径兼容**：同时支持 GitHub Pages（`*.github.io`）和 `raw.githubusercontent.com` 直链，自带简洁的 `index.html` 网页阅读器。

---

## 快速部署（3 分钟上线）

### 1. 推送到你的 GitHub 仓库

建议创建为 **Public（公开）仓库**（公开仓库免费享有无限 GitHub Actions 分钟数和免鉴权 GitHub Pages）：

```bash
git init -b main
git add .
git commit -m "init: telegram rss via github actions"
git remote add origin https://github.com/<你的用户名>/<仓库名>.git
git push -u origin main
```

### 2. 等待首次 Action 运行完成

推送后，进入 GitHub 仓库的 **Actions** 标签页，会看到 `Update Telegram RSS` 工作流自动运行，并在几秒内生成 `gh-pages` 分支。

> 如果没有自动触发，可在 **Actions -> Update Telegram RSS -> Run workflow** 手动点一次。

### 3. 开启 GitHub Pages

进入仓库 **Settings -> Pages**：

- **Source** 选择 `Deploy from a branch`
- **Branch** 选择 `gh-pages`、目录选 `/ (root)`，点击 **Save**

等待约 1 分钟后，以下地址即可直接访问和订阅：

| 用途 | 订阅地址 |
| --- | --- |
| 网页预览 & 一键复制订阅地址 | `https://<你的用户名>.github.io/<仓库名>/` |
| `@Augists` RSS 2.0（推荐） | `https://<你的用户名>.github.io/<仓库名>/feeds/augists.xml` |
| `@Augists` Atom 1.0 | `https://<你的用户名>.github.io/<仓库名>/feeds/augists.atom.xml` |
| 聚合全部频道 RSS | `https://<你的用户名>.github.io/<仓库名>/feeds/all.xml` |
| OPML 批量导入 | `https://<你的用户名>.github.io/<仓库名>/feeds.opml` |

### 如果公司屏蔽了 `github.io`，但能访问 `raw.githubusercontent.com`

1. 直接使用 Raw 地址订阅：
   `https://raw.githubusercontent.com/<你的用户名>/<仓库名>/gh-pages/feeds/augists.xml`
2. 同时把 `config.toml` 中的 `url_mode` 改为 `"raw"`（或在仓库 Settings -> Secrets and variables -> Actions -> Variables 中设置 `RSS_URL_MODE = raw`），这样 RSS 内部的图片链接也会全部走 `raw.githubusercontent.com`。

---

## 自定义配置

编辑 [config.toml](config.toml)：

- **添加更多公开频道**：直接追加 `[[channels]]` 段落即可：
  ```toml
  [[channels]]
  username = "Augists"

  [[channels]]
  username = "another_public_channel"
  # slug = "custom-name"   # 可选，决定 feeds/<slug>.xml 文件名
  # title = "自定义标题"    # 可选，留空则自动读取频道名
  ```
- **修改更新频率**：编辑 `.github/workflows/update-rss.yml` 中的 `cron: "*/30 * * * *"`（例如改为 `*/15 * * * *` 每 15 分钟更新一次）。
- **关闭图片镜像 / Telegraph 展开**：在 `config.toml` 中分别设置 `mirror_images = false` 或 `expand_telegraph = false`。

---

## 本地测试

```bash
# 运行全部单元测试
python3 -m unittest discover -s tests -v

# 本地抓取并生成 dist/（可指定 --base-url 模拟 Pages 路径）
python3 scripts/build_rss.py --out-dir dist --base-url "https://example.github.io/rss-tg"
```
