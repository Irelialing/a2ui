// 同步写入版本的日志文件句柄
// 使用 fd（文件描述符）配合 writeSync 实现立即落盘，
// 避免流式写入的缓冲问题导致日志丢失。
import { spawn } from "node:child_process";
// 引入同步文件系统 API：openSync（打开文件）、writeSync（同步写入）、closeSync（同步关闭）、fsyncSync（强制刷盘）
import { closeSync, fsyncSync, openSync, writeSync } from "node:fs";
import { resolve } from "node:path";

const args = process.argv.slice(2);
const debug = args.includes("--debug");
const logIndex = args.indexOf("--log");
const logPath = logIndex >= 0 ? args[logIndex + 1] : "";
const isWindows = process.platform === "win32";

const env = {
  ...process.env,
  PYTHONUTF8: "1",
  PYTHONIOENCODING: "utf-8",
};

if (debug) {
  env.LOG_LEVEL = "debug";
}

// 日志文件描述符，-1 表示未创建
let logFd = -1;
if (logPath) {
  try {
    // 解析为绝对路径
    const absLogPath = resolve(logPath);
    // 以写入模式打开文件（O_WRONLY | O_CREAT | O_TRUNC）
    logFd = openSync(absLogPath, "w");
    // 写入 UTF-8 BOM 头，确保编辑器正确识别编码
    writeSync(logFd, "\uFEFF");
    // 立即强制刷盘
    fsyncSync(logFd);
    // 输出提示，让用户知道日志已开启
    process.stdout.write(`[dev-run] 日志将同步写入: ${absLogPath}\n`);
  } catch (err) {
    // 文件创建失败时降级为仅控制台输出
    process.stderr.write(`[dev-run] 创建日志文件失败: ${err.message}\n`);
    logFd = -1;
  }
}

/**
 * 写入日志内容到控制台和日志文件
 * @param {string|Buffer} chunk - 要写入的内容
 * @description 每次写入都使用 writeSync 同步刷盘，确保日志不会因进程异常退出而丢失
 */
const write = (chunk) => {
  // 始终输出到控制台
  process.stdout.write(chunk);
  // 如果日志文件已创建，同步写入
  if (logFd >= 0) {
    try {
      writeSync(logFd, chunk);
      // 每次写入后立即强制刷盘（fsyncSync）
      // 这一步是确保日志不丢失的关键：即使进程被强制杀死，数据也在磁盘上
      fsyncSync(logFd);
    } catch (err) {
      // 写入失败时降级处理，不影响主流程
      process.stderr.write(`[dev-run] 写入日志失败: ${err.message}\n`);
    }
  }
};

/**
 * 获取当前时间戳字符串
 * 格式：YYYY-MM-DD HH:MM:SS.mmm（精确到毫秒）
 * @returns {string} 格式化的时间字符串
 */
const getTimestamp = () => {
  const now = new Date();
  // 手动格式化时间戳，避免 toISOString() 在不同环境下格式差异
  const pad = (num, length = 2) => String(num).padStart(length, "0");
  return (
    `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ` +
    `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}.` +
    `${pad(now.getMilliseconds(), 3)}`
  );
};

/**
 * 为日志的每一行添加子进程名前缀和时间戳
 * @param {string} name - 子进程名（ui/agent）
 * @param {Buffer|string} chunk - 原始输出数据
 * @returns {string} 添加前缀和时间戳后的字符串
 * @description 每一行都会加上 [时间戳] [name] 前缀，便于追踪日志时序
 */
const prefixLines = (name, chunk) => {
  // 在处理新批次日志时获取一次时间戳，保证同一批日志时间一致
  const timestamp = getTimestamp();
  const text = chunk.toString("utf8");
  const lines = text.split(/\r?\n/);
  return lines
    .map((line, index) => {
      // 跳过最后一行（通常是空行，因为 split 后末尾会产生空字符串）
      if (line === "" && index === lines.length - 1) {
        return "";
      }
      // 格式：[时间戳] [子进程名] 日志内容
      return `[${timestamp}] [${name}] ${line}`;
    })
    .join("\n");
};

const spawnCommand = (name, command, commandArgs) => {
  const commandLine = `chcp 65001>nul && ${command} ${commandArgs.join(" ")}`.trim();
  const actualCommand = isWindows ? "cmd.exe" : command;
  const actualArgs = isWindows ? ["/d", "/s", "/c", commandLine] : commandArgs;

  const child = spawn(actualCommand, actualArgs, {
    env,
    shell: false,
    windowsHide: false,
  });

  child.stdout.on("data", (chunk) => write(prefixLines(name, chunk)));
  child.stderr.on("data", (chunk) => write(prefixLines(name, chunk)));
  return child;
};

const nextCommand = isWindows ? "node_modules\\.bin\\next.cmd" : "node_modules/.bin/next";
const agentCommand = isWindows ? "scripts\\run-agent.bat" : "scripts/run-agent.sh";

const children = [
  spawnCommand("ui", nextCommand, ["dev", "--turbopack"]),
  spawnCommand("agent", agentCommand, []),
];

let shuttingDown = false;

const stopChildren = (except) => {
  for (const child of children) {
    if (child !== except && !child.killed) {
      if (isWindows) {
        spawn("taskkill", ["/pid", String(child.pid), "/t", "/f"], {
          stdio: "ignore",
          windowsHide: true,
        });
      } else {
        child.kill();
      }
    }
  }
};

for (const child of children) {
  child.on("exit", (code, signal) => {
    if (shuttingDown) {
      return;
    }
    shuttingDown = true;
    stopChildren(child);
    // 同步关闭日志文件，确保所有数据落盘后再退出
    if (logFd >= 0) {
      try {
        fsyncSync(logFd);  // 最后一次强制刷盘
        closeSync(logFd);   // 关闭文件描述符
        logFd = -1;
      } catch {
        // 忽略关闭错误
      }
    }
    if (signal) {
      process.kill(process.pid, signal);
      return;
    }
    process.exit(code ?? 0);
  });
}

// 同步关闭日志文件的辅助函数
const closeLogFile = () => {
  if (logFd >= 0) {
    try {
      fsyncSync(logFd);
      closeSync(logFd);
      logFd = -1;
    } catch {
      // 忽略关闭错误
    }
  }
};

process.on("SIGINT", () => {
  shuttingDown = true;
  stopChildren();
  closeLogFile();
  process.exit(130);
});

process.on("SIGTERM", () => {
  shuttingDown = true;
  stopChildren();
  closeLogFile();
  process.exit(143);
});
