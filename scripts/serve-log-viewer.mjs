// 简易静态文件服务器 - 用于查看 dev-run.log
// 使用方法：在项目根目录执行 node scripts/serve-log-viewer.mjs
// 然后访问 http://localhost:8080/dev-log-viewer.html

import { createServer } from "node:http";
import { createReadStream, existsSync, readFileSync, statSync } from "node:fs";
import { extname, join, resolve } from "node:path";

const PORT = process.env.LOG_VIEWER_PORT ? parseInt(process.env.LOG_VIEWER_PORT, 10) : 8080;
const ROOT = resolve(process.cwd());

// MIME 类型映射
const MIME_TYPES = {
  ".html": "text/html; charset=utf-8",
  ".log": "text/plain; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".ico": "image/x-icon",
};

const server = createServer((req, res) => {
  // 仅允许 GET 和 HEAD 方法
  if (req.method !== "GET" && req.method !== "HEAD") {
    res.writeHead(405, { "Content-Type": "text/plain" });
    res.end("Method Not Allowed");
    return;
  }

  // URL 解码并解析路径
  const decodedUrl = decodeURIComponent(req.url || "/");
  // 防止路径穿越攻击
  const safePath = decodedUrl.replace(/\.\./g, "");
  // 拼出绝对路径
  const filePath = join(ROOT, safePath);

  // 必须在 ROOT 范围内
  if (!filePath.startsWith(ROOT)) {
    res.writeHead(403, { "Content-Type": "text/plain" });
    res.end("Forbidden");
    return;
  }

  // 检查文件是否存在
  if (!existsSync(filePath)) {
    res.writeHead(404, { "Content-Type": "text/plain" });
    res.end("Not Found: " + safePath);
    return;
  }

  // 必须是文件，不能是目录
  const stat = statSync(filePath);
  if (!stat.isFile()) {
    res.writeHead(404, { "Content-Type": "text/plain" });
    res.end("Not a file");
    return;
  }

  // 设置 CORS 头，允许跨域访问日志文件
  const ext = extname(filePath).toLowerCase();
  const contentType = MIME_TYPES[ext] || "application/octet-stream";
  const headers = {
    "Content-Type": contentType,
    // 关键：允许跨域读取（前端 fetch 需要）
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
    "Access-Control-Allow-Headers": "Range",
    // 禁用缓存，确保实时获取最新日志
    "Cache-Control": "no-cache, no-store, must-revalidate",
    "Pragma": "no-cache",
    "Expires": "0",
  };

  // 支持 Range 请求（前端增量读取日志）
  const range = req.headers.range;
  if (range && ext === ".log") {
    // 格式：bytes=START-
    const match = range.match(/bytes=(\d+)-/);
    if (match) {
      const start = parseInt(match[1], 10);
      const end = stat.size - 1;
      if (start <= end) {
        res.writeHead(206, {
          ...headers,
          "Content-Range": `bytes ${start}-${end}/${stat.size}`,
          "Content-Length": String(end - start + 1),
        });
        const stream = createReadStream(filePath, { start, end });
        stream.pipe(res);
        return;
      }
    }
  }

  // 普通请求：返回整个文件
  res.writeHead(200, {
    ...headers,
    "Content-Length": String(stat.size),
  });

  if (req.method === "HEAD") {
    res.end();
    return;
  }

  // 读取并返回文件内容
  const content = readFileSync(filePath);
  res.end(content);
});

server.listen(PORT, () => {
  console.log(`\n📋 日志查看服务已启动`);
  console.log(`   访问地址: http://localhost:${PORT}/dev-log-viewer.html`);
  console.log(`   日志文件: ${join(ROOT, "dev-run.log")}`);
  console.log(`   按 Ctrl+C 停止服务\n`);
});

// 优雅关闭
process.on("SIGINT", () => {
  console.log("\n正在关闭日志查看服务...");
  server.close(() => {
    console.log("服务已停止");
    process.exit(0);
  });
});
