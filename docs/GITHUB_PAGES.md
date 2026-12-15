# GitHub Pages 网站

项目首页是 [youshengithub.github.io/y_compiler](https://youshengithub.github.io/y_compiler/)。仓库的 Pages 发布源为 **Deploy from a branch → add_struct → /docs**。网页入口是 `docs/index.html`，样式和交互分别在 `docs/style.css` 与 `docs/site.js`。空的 `docs/.nojekyll` 让 GitHub 直接发布静态文件。

## 预览

`docs/learn.html` 是离线编译实验室。修改 `src/learn.*`、课堂示例或编译器行为后，在仓库根目录运行 `python main.py learn -o docs/learn.html` 重新生成，浏览器直接打开即可。这个页面只嵌入随仓库提供的课堂程序和它们的编译结果。

在仓库根目录运行下面的命令，然后访问 `http://127.0.0.1:8000/`。

```sh
python -m http.server 8000 --bind 127.0.0.1 --directory docs
```

示例源码和 VM 输出都在 `index.html` 中。修改示例时，把对应代码复制到一个 `.y` 文件，用 `yc 文件名.y --target vm` 核对输出，再更新网页。浏览器播放预先记录的输出，并提供复制和下载源文件。

首页的安装命令使用 0.1.310 预览版，开发者手册仍链接到附有 PDF 的 0.1.309 预览版。发布新版本后，核对 `index.html` 里的安装命令、课堂功能提示和下载链接。
