import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { EventEmitter } from 'node:events';
import { randomBytes } from 'node:crypto';
import { mkdir, readdir, readFile, rename, rm, stat, unlink, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import readline from 'node:readline';
import { setTimeout as delay } from 'node:timers/promises';

const LOCK_DIR = path.join(os.tmpdir(), 'open-deeptutor-win32-gui-lock');
const QUEUE_DIR = path.join(os.tmpdir(), 'open-deeptutor-win32-gui-queue');
const LOCK_STALE_MS = 120_000;
const OWNERLESS_GRACE_MS = 3_000;
let localTicketSeq = 0;

function isProcessAlive(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return error.code === 'EPERM';
  }
}

async function reclaimStaleLock(token) {
  let stale = false;
  try {
    const owner = JSON.parse(await readFile(path.join(LOCK_DIR, 'owner.json'), 'utf8'));
    const expired = !Number.isFinite(owner?.startedAt) || Date.now() - owner.startedAt > LOCK_STALE_MS;
    stale = expired || !isProcessAlive(owner?.pid);
  } catch (error) {
    if (error.code === 'ENOENT' || error instanceof SyntaxError) {
      const info = await stat(LOCK_DIR).catch(() => null);
      stale = Boolean(info && Date.now() - info.mtimeMs > OWNERLESS_GRACE_MS);
    }
  }
  if (!stale) return false;
  const trash = `${LOCK_DIR}.stale.${token}`;
  try {
    await rename(LOCK_DIR, trash);
    await rm(trash, { recursive: true, force: true }).catch(() => {});
    return true;
  } catch {
    return false;
  }
}

async function pruneAndCheckTurn(myTicketName) {
  const entries = (await readdir(QUEUE_DIR).catch(() => [])).filter(name => name.endsWith('.ticket')).sort();
  for (const name of entries) {
    if (name === myTicketName) return true;
    const ticketPath = path.join(QUEUE_DIR, name);
    try {
      const meta = JSON.parse(await readFile(ticketPath, 'utf8'));
      const expired = !Number.isFinite(meta?.createdAt) || Date.now() - meta.createdAt > LOCK_STALE_MS * 2;
      if (expired || !isProcessAlive(meta?.pid)) {
        await unlink(ticketPath).catch(() => {});
        continue;
      }
      return false;
    } catch (error) {
      if (error.code === 'ENOENT') continue;
      const info = await stat(ticketPath).catch(() => null);
      if (!info || Date.now() - info.mtimeMs > OWNERLESS_GRACE_MS) {
        await unlink(ticketPath).catch(() => {});
        continue;
      }
      return false;
    }
  }
  return true;
}

/**
 * Windows refuses to rename the lock while a waiting worker has owner.json
 * open. Giving up would hold every other worker until LOCK_STALE_MS.
 */
async function renameReleasedLock(releaseDir) {
  for (let attempt = 0; ; attempt += 1) {
    try {
      await rename(LOCK_DIR, releaseDir);
      return;
    } catch (error) {
      if (!['EPERM', 'EACCES', 'EBUSY'].includes(error.code) || attempt === 100) throw error;
      await delay(5 + Math.floor(Math.random() * 20));
    }
  }
}

/** FIFO, atomic-rename Win32 GUI lock preventing foreground/clipboard collisions and worker starvation. */
export async function withWin32GuiLock(fn, timeoutMs = 180_000) {
  const deadline = Date.now() + timeoutMs;
  const token = `${process.pid}-${Date.now()}-${++localTicketSeq}-${randomBytes(4).toString('hex')}`;
  await mkdir(QUEUE_DIR, { recursive: true });
  const ticketName = `${String(Date.now()).padStart(15, '0')}-${String(process.pid).padStart(8, '0')}-${String(localTicketSeq).padStart(6, '0')}-${randomBytes(3).toString('hex')}.ticket`;
  const ticketPath = path.join(QUEUE_DIR, ticketName);
  await writeFile(ticketPath, JSON.stringify({ pid: process.pid, createdAt: Date.now(), token }));

  let acquired = false;
  try {
    while (!acquired) {
      if (await pruneAndCheckTurn(ticketName)) {
        try {
          await mkdir(LOCK_DIR);
          await writeFile(
            path.join(LOCK_DIR, 'owner.json'),
            JSON.stringify({ token, pid: process.pid, startedAt: Date.now() }),
          );
          acquired = true;
          break;
        } catch (error) {
          if (error.code !== 'EEXIST') throw error;
          if (await reclaimStaleLock(token)) continue;
        }
      } else {
        await reclaimStaleLock(token);
      }
      assert.ok(Date.now() < deadline, 'Timed out waiting for Win32 GUI test lock');
      await delay(40);
    }
    return await fn();
  } finally {
    if (acquired) {
      try {
        const current = JSON.parse(await readFile(path.join(LOCK_DIR, 'owner.json'), 'utf8'));
        if (current?.token === token) {
          const releaseDir = `${LOCK_DIR}.rel.${token}`;
          await renameReleasedLock(releaseDir);
          await rm(releaseDir, { recursive: true, force: true }).catch(() => {});
        }
      } catch {
        // Another worker only reclaims LOCK_DIR if LOCK_STALE_MS expired.
      }
    }
    await unlink(ticketPath).catch(() => {});
  }
}

/** Runtime stub for main.mjs fixtures that also supports cold-start reopens in the same home. */
const fixtureManifest = { runtimeId: 'win32-native-fixture', coreVersion: '0.0.0', signature: 'fixture' };

export async function installBundle() {
  return { destination: '', manifest: fixtureManifest };
}

export async function verifiedInstalledManifest() {
  return fixtureManifest;
}

export function bundleConfig() {
  return {};
}

export function startupRuntime({ saved }) {
  return { current: saved, upgrade: false, seedError: null, replaceUntrusted: false };
}

export function fork() {
  const child = new EventEmitter();
  child.stderr = new EventEmitter();
  child.exitCode = null;
  child.connected = true;
  child.send = ({ type }) => queueMicrotask(() => {
    if (type === 'start') {
      child.emit('message', {
        phase: 'ready',
        url: process.env.OPEN_DEEPTUTOR_NATIVE_TEST_URL,
      });
    } else if (type === 'stop') {
      child.exitCode = 0;
      child.connected = false;
      child.emit('exit', 0);
    }
  });
  return child;
}

const POWERSHELL_HELPER_SCRIPT = `
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$csharp = @"
using System;
using System.Runtime.InteropServices;
using System.Threading;

public static class Win32Native {
  [StructLayout(LayoutKind.Sequential)]
  public struct MOUSEINPUT {
    public int dx;
    public int dy;
    public uint mouseData;
    public uint dwFlags;
    public uint time;
    public IntPtr dwExtraInfo;
  }

  [StructLayout(LayoutKind.Sequential)]
  public struct KEYBDINPUT {
    public ushort wVk;
    public ushort wScan;
    public uint dwFlags;
    public uint time;
    public IntPtr dwExtraInfo;
  }

  [StructLayout(LayoutKind.Sequential)]
  public struct HARDWAREINPUT {
    public uint uMsg;
    public ushort wParamL;
    public ushort wParamH;
  }

  [StructLayout(LayoutKind.Explicit)]
  public struct InputUnion {
    [FieldOffset(0)] public MOUSEINPUT mi;
    [FieldOffset(0)] public KEYBDINPUT ki;
    [FieldOffset(0)] public HARDWAREINPUT hi;
  }

  [StructLayout(LayoutKind.Sequential)]
  public struct INPUT {
    public uint type;
    public InputUnion u;
  }

  public const uint INPUT_MOUSE = 0;
  public const uint INPUT_KEYBOARD = 1;
  public const uint KEYEVENTF_KEYUP = 0x0002;
  public const uint MOUSEEVENTF_MOVE = 0x0001;

  [DllImport("user32.dll", SetLastError = true)]
  public static extern uint SendInput(uint nInputs, INPUT[] pInputs, int cbSize);

  [DllImport("user32.dll")]
  public static extern uint MapVirtualKey(uint uCode, uint uMapType);

  [DllImport("user32.dll")]
  public static extern IntPtr GetForegroundWindow();

  [DllImport("user32.dll")]
  public static extern bool SetForegroundWindow(IntPtr hWnd);

  [DllImport("user32.dll")]
  public static extern bool BringWindowToTop(IntPtr hWnd);

  [DllImport("user32.dll")]
  public static extern bool IsChild(IntPtr hWndParent, IntPtr hWnd);

  [DllImport("user32.dll")]
  public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);

  [DllImport("user32.dll")]
  public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);

  [DllImport("kernel32.dll")]
  public static extern uint GetCurrentThreadId();

  [DllImport("user32.dll")]
  public static extern int GetSystemMetrics(int nIndex);

  [DllImport("user32.dll")]
  public static extern uint GetDpiForSystem();

  public static int InputStructSize() {
    return Marshal.SizeOf(typeof(INPUT));
  }

  public static long CurrentForeground() {
    return GetForegroundWindow().ToInt64();
  }

  public static bool IsWindowForeground(IntPtr hwnd) {
    IntPtr fg = GetForegroundWindow();
    return fg == hwnd || (fg != IntPtr.Zero && IsChild(hwnd, fg));
  }

  public static bool EnsureForeground(ulong hwndValue) {
    IntPtr hwnd = new IntPtr(unchecked((long)hwndValue));
    for (int attempt = 0; attempt < 6; attempt++) {
      if (IsWindowForeground(hwnd)) return true;

      INPUT nudge = new INPUT();
      nudge.type = INPUT_MOUSE;
      nudge.u.mi.dwFlags = MOUSEEVENTF_MOVE;
      SendInput(1, new INPUT[] { nudge }, Marshal.SizeOf(typeof(INPUT)));

      IntPtr fg = GetForegroundWindow();
      uint curThread = GetCurrentThreadId();
      uint dummyPid;
      uint fgThread = fg != IntPtr.Zero ? GetWindowThreadProcessId(fg, out dummyPid) : 0;
      uint targetThread = GetWindowThreadProcessId(hwnd, out dummyPid);
      bool attachedFg = false;
      bool attachedTarget = false;
      try {
        if (fgThread != 0 && fgThread != curThread) {
          attachedFg = AttachThreadInput(curThread, fgThread, true);
        }
        if (targetThread != 0 && targetThread != curThread && targetThread != fgThread) {
          attachedTarget = AttachThreadInput(curThread, targetThread, true);
        }
        BringWindowToTop(hwnd);
        SetForegroundWindow(hwnd);
      } finally {
        if (attachedTarget) AttachThreadInput(curThread, targetThread, false);
        if (attachedFg) AttachThreadInput(curThread, fgThread, false);
      }
      Thread.Sleep(15);
      if (IsWindowForeground(hwnd)) return true;
    }
    return IsWindowForeground(hwnd);
  }

  private static INPUT MakeKey(ushort vk, bool keyUp) {
    INPUT inp = new INPUT();
    inp.type = INPUT_KEYBOARD;
    inp.u.ki.wVk = vk;
    inp.u.ki.wScan = (ushort)MapVirtualKey(vk, 0);
    inp.u.ki.dwFlags = keyUp ? KEYEVENTF_KEYUP : 0;
    return inp;
  }

  private static void SendOne(INPUT inp) {
    int cb = Marshal.SizeOf(typeof(INPUT));
    uint sent = SendInput(1, new INPUT[] { inp }, cb);
    if (sent != 1) {
      throw new InvalidOperationException("SendInput failed with Win32 error " + Marshal.GetLastWin32Error());
    }
  }

  public static int SendChord(ulong hwndValue, ushort[] modifiers, ushort key) {
    EnsureForeground(hwndValue);
    int modCount = modifiers != null ? modifiers.Length : 0;
    int total = 0;
    for (int i = 0; i < modCount; i++) {
      SendOne(MakeKey(modifiers[i], false));
      total++;
    }
    if (modCount > 0) Thread.Sleep(5);
    SendOne(MakeKey(key, false));
    total++;
    Thread.Sleep(8);
    SendOne(MakeKey(key, true));
    total++;
    if (modCount > 0) Thread.Sleep(5);
    for (int i = modCount - 1; i >= 0; i--) {
      SendOne(MakeKey(modifiers[i], true));
      total++;
    }
    return total;
  }

  public static int TypeAscii(ulong hwndValue, string text) {
    EnsureForeground(hwndValue);
    int total = 0;
    foreach (char c in text) {
      if (c >= 'a' && c <= 'z') {
        ushort vk = (ushort)(c - 'a' + 0x41);
        SendOne(MakeKey(vk, false));
        Thread.Sleep(3);
        SendOne(MakeKey(vk, true));
        Thread.Sleep(3);
        total += 2;
      } else if (c >= 'A' && c <= 'Z') {
        total += SendChord(hwndValue, new ushort[] { 0x10 }, (ushort)c);
        Thread.Sleep(3);
      } else if (c >= '0' && c <= '9') {
        ushort vk = (ushort)c;
        SendOne(MakeKey(vk, false));
        Thread.Sleep(3);
        SendOne(MakeKey(vk, true));
        Thread.Sleep(3);
        total += 2;
      } else if (c == ' ') {
        SendOne(MakeKey(0x20, false));
        Thread.Sleep(3);
        SendOne(MakeKey(0x20, true));
        Thread.Sleep(3);
        total += 2;
      } else if (c == '-') {
        SendOne(MakeKey(0xBD, false));
        Thread.Sleep(3);
        SendOne(MakeKey(0xBD, true));
        Thread.Sleep(3);
        total += 2;
      } else {
        throw new ArgumentException("Unsupported ASCII character in TypeAscii: " + c);
      }
    }
    return total;
  }
}
"@

Add-Type -TypeDefinition $csharp -Language CSharp

$ready = @{
  ready = $true
  smCmonitors = [Win32Native]::GetSystemMetrics(80)
  virtualScreenWidth = [Win32Native]::GetSystemMetrics(78)
  virtualScreenHeight = [Win32Native]::GetSystemMetrics(79)
  systemDpi = [Win32Native]::GetDpiForSystem()
  inputStructSize = [Win32Native]::InputStructSize()
} | ConvertTo-Json -Compress
[Console]::Out.WriteLine($ready)
[Console]::Out.Flush()

while ($null -ne ($line = [Console]::In.ReadLine())) {
  if ([string]::IsNullOrWhiteSpace($line)) { continue }
  try {
    $cmd = $line | ConvertFrom-Json
    if ($cmd.op -eq 'quit') {
      [Console]::Out.WriteLine('{"ok":true}')
      [Console]::Out.Flush()
      break
    }
    $hwnd = [uint64]::Parse([string]$cmd.hwnd)
    $hwndPtr = [IntPtr]::new([int64]$hwnd)
    if ($cmd.op -eq 'focus') {
      $matched = [Win32Native]::EnsureForeground($hwnd)
      $resp = @{
        ok = $true
        fgMatched = $matched
        fgHwnd = [string][Win32Native]::CurrentForeground()
      }
    } elseif ($cmd.op -eq 'type') {
      $sent = [Win32Native]::TypeAscii($hwnd, [string]$cmd.text)
      $resp = @{
        ok = $true
        eventsSent = $sent
        fgMatched = [Win32Native]::IsWindowForeground($hwndPtr)
        fgHwnd = [string][Win32Native]::CurrentForeground()
      }
    } elseif ($cmd.op -eq 'chord') {
      $mods = @()
      if ($null -ne $cmd.mods) {
        foreach ($m in $cmd.mods) { $mods += [uint16]$m }
      }
      $sent = [Win32Native]::SendChord($hwnd, [uint16[]]$mods, [uint16]$cmd.key)
      $resp = @{
        ok = $true
        eventsSent = $sent
        fgMatched = [Win32Native]::IsWindowForeground($hwndPtr)
        fgHwnd = [string][Win32Native]::CurrentForeground()
      }
    } else {
      throw "Unknown op: $($cmd.op)"
    }
    [Console]::Out.WriteLine(($resp | ConvertTo-Json -Compress))
    [Console]::Out.Flush()
  } catch {
    $err = @{ ok = $false; error = $_.Exception.Message } | ConvertTo-Json -Compress
    [Console]::Out.WriteLine($err)
    [Console]::Out.Flush()
  }
}
`;

export function readNativeWindowHandle(window) {
  const buf = window.getNativeWindowHandle();
  return (buf.length >= 8 ? buf.readBigUInt64LE(0) : BigInt(buf.readUInt32LE(0))).toString();
}

/** Spawn a persistent PowerShell P/Invoke worker for fast user32.dll SendInput calls. */
export async function startWin32Helper() {
  const encoded = Buffer.from(POWERSHELL_HELPER_SCRIPT, 'utf16le').toString('base64');
  const child = spawn(
    'powershell.exe',
    ['-NoProfile', '-NoLogo', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', encoded],
    { stdio: ['pipe', 'pipe', 'pipe'] },
  );
  let stderr = '';
  child.stderr.on('data', chunk => { stderr += chunk.toString(); });

  const rl = readline.createInterface({ input: child.stdout, crlfDelay: Infinity });
  const queue = [];
  let waiter = null;
  let closed = false;

  rl.on('line', line => {
    const trimmed = line.trim();
    if (!trimmed) return;
    if (waiter) {
      const resolve = waiter;
      waiter = null;
      resolve(trimmed);
    } else {
      queue.push(trimmed);
    }
  });
  child.once('close', () => {
    closed = true;
    if (waiter) {
      const resolve = waiter;
      waiter = null;
      resolve(null);
    }
  });

  async function nextLine(label, timeoutMs = 15_000) {
    if (queue.length > 0) return queue.shift();
    assert.ok(!closed, `PowerShell helper exited before ${label}: ${stderr}`);
    const line = await Promise.race([
      new Promise(resolve => { waiter = resolve; }),
      delay(timeoutMs).then(() => {
        throw new Error(`Timed out waiting for PowerShell helper (${label}): ${stderr}`);
      }),
    ]);
    assert.ok(line !== null, `PowerShell helper closed during ${label}: ${stderr}`);
    return line;
  }

  const hello = JSON.parse(await nextLine('startup'));
  assert.equal(hello.ready, true, `Unexpected helper startup payload: ${JSON.stringify(hello)}`);

  async function request(payload) {
    child.stdin.write(`${JSON.stringify(payload)}\n`);
    const raw = await nextLine(payload.op);
    const parsed = JSON.parse(raw);
    assert.equal(parsed.ok, true, `Win32 helper ${payload.op} failed: ${parsed.error ?? raw}`);
    return parsed;
  }

  return {
    metrics: {
      smCmonitors: hello.smCmonitors,
      virtualScreenWidth: hello.virtualScreenWidth,
      virtualScreenHeight: hello.virtualScreenHeight,
      systemDpi: hello.systemDpi,
      inputStructSize: hello.inputStructSize,
    },
    focus: hwnd => request({ op: 'focus', hwnd }),
    type: (hwnd, text) => request({ op: 'type', hwnd, text }),
    chord: (hwnd, mods, key) => request({ op: 'chord', hwnd, mods, key }),
    async stop() {
      if (closed) return;
      try {
        child.stdin.write('{"op":"quit"}\n');
        child.stdin.end();
        await Promise.race([
          new Promise(resolve => child.once('close', resolve)),
          delay(1500),
        ]);
      } finally {
        rl.close();
        if (!closed) child.kill();
      }
    },
  };
}
