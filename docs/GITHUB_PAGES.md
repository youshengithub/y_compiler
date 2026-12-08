# GitHub Pages 网站

项目首页是 [youshengithub.github.io/y_compiler](https://youshengithub.github.io/y_compiler/)。仓库的 Pages 发布源为 **Deploy from a branch → add_struct → /docs**。网页入口是 `docs/index.html`，样式和交互分别在 `docs/style.css` 与 `docs/site.js`。空的 `docs/.nojekyll` 让 GitHub 直接发布静态文件。

## 预览

在仓库根目录运行下面的命令，然后访问 `http://127.0.0.1:8000/`。

```sh
python -m http.server 8000 --bind 127.0.0.1 --directory docs
```

示例源码和 VM 输出都在 `index.html` 中。修改示例时，把对应代码复制到一个 `.y` 文件，用 `yc 文件名.y --target vm` 核对输出，再更新网页。浏览器播放预先记录的输出，并提供复制和下载源文件。

首页的安装包和手册链接指向同一 GitHub Release。发布新版本后，在 `index.html` 中一起更新版本号、下载链接和安装命令。
