import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";

// jsdom has no layout/ResizeObserver implementation. Geometry-specific tests
// replace this with a controlled observer; unrelated component tests need only
// the browser API shape so mounting the shared scroll hook remains possible.
if (typeof globalThis.ResizeObserver === "undefined") {
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

Object.defineProperty(globalThis, "IS_REACT_ACT_ENVIRONMENT", {
  configurable: true,
  value: true,
  writable: true,
});

const storageMaps = new WeakMap<Storage, Map<string, string>>();

function storageMap(instance: Storage): Map<string, string> {
  let map = storageMaps.get(instance);
  if (!map) {
    map = new Map<string, string>();
    storageMaps.set(instance, map);
  }
  return map;
}

class MemoryStorage implements Storage {
  [name: string]: unknown;

  get length(): number {
    return storageMap(this).size;
  }

  clear(): void {
    storageMap(this).clear();
  }

  getItem(key: string): string | null {
    return storageMap(this).get(String(key)) ?? null;
  }

  key(index: number): string | null {
    return [...storageMap(this).keys()][index] ?? null;
  }

  removeItem(key: string): void {
    storageMap(this).delete(String(key));
  }

  setItem(key: string, value: string): void {
    storageMap(this).set(String(key), String(value));
  }
}

function createMemoryStorage(): Storage {
  const target = new MemoryStorage();
  const values = new Map<string, string>();
  const proxy = new Proxy(target, {
    get(current, prop, receiver) {
      if (typeof prop === "symbol" || prop in current) {
        return Reflect.get(current, prop, receiver);
      }
      return values.get(prop);
    },
    set(current, prop, value, receiver) {
      if (typeof prop === "string" && !(prop in current)) {
        (receiver as Storage).setItem(prop, String(value));
        return true;
      }
      return Reflect.set(current, prop, value, receiver);
    },
    deleteProperty(current, prop) {
      if (typeof prop === "string" && !(prop in current)) {
        (proxy as Storage).removeItem(prop);
        return true;
      }
      return Reflect.deleteProperty(current, prop);
    },
    has(current, prop) {
      return (typeof prop === "string" && values.has(prop)) || Reflect.has(current, prop);
    },
    ownKeys() {
      return [...values.keys()];
    },
    getOwnPropertyDescriptor(current, prop) {
      if (typeof prop === "string" && values.has(prop)) {
        return {
          configurable: true,
          enumerable: true,
          value: values.get(prop),
          writable: true,
        };
      }
      return Reflect.getOwnPropertyDescriptor(current, prop);
    },
  });
  storageMaps.set(target, values);
  storageMaps.set(proxy, values);
  return proxy;
}

// Node 25 exposes an incomplete experimental localStorage object unless a
// backing file is configured. Install deterministic in-memory storage that
// shares Storage.prototype and enumerable keys so spies and Object.keys match
// browser Web Storage on supported CI Node 22 and local Node.
Object.defineProperty(globalThis, "Storage", {
  configurable: true,
  value: MemoryStorage,
});
Object.defineProperty(globalThis, "localStorage", {
  configurable: true,
  value: createMemoryStorage(),
});
Object.defineProperty(globalThis, "sessionStorage", {
  configurable: true,
  value: createMemoryStorage(),
});

Object.defineProperty(window, "matchMedia", {
  configurable: true,
  value: vi.fn((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(() => false),
  })),
});

// jsdom intentionally leaves canvas rendering unimplemented and logs an error
// every time a component probes for a 2D context. Tests that need drawing
// provide their own mock; the shared default keeps unrelated render tests quiet.
Object.defineProperty(HTMLCanvasElement.prototype, "getContext", {
  configurable: true,
  value: vi.fn(() => null),
});

const originalConsoleError = console.error;
const actWarning =
  /(?:not wrapped in act|testing environment is not configured to support act)/i;

beforeEach(() => {
  vi.spyOn(console, "error").mockImplementation((...args: unknown[]) => {
    const message = args.map(String).join(" ");
    if (actWarning.test(message)) {
      throw new Error(`Unexpected React act warning: ${message}`);
    }
    originalConsoleError(...args);
  });
});

afterEach(() => {
  cleanup();
  localStorage.clear();
  sessionStorage.clear();
  vi.restoreAllMocks();
});
