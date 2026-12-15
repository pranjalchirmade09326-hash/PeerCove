import type { NextConfig } from "next";
import createNextIntlPlugin from "next-intl/plugin";
import path from "node:path";

const nextConfig: NextConfig = {
  /* config options here */
  outputFileTracingRoot: path.join(__dirname),
  typescript: {
    ignoreBuildErrors: true,
  },
  onDemandEntries: {
    maxInactiveAge: 3600 * 1000,
    pagesBufferLength: 25,
  },
  output:
    process.platform === "win32" && process.env.NEXT_STANDALONE !== "true"
      ? undefined
      : "standalone",
  experimental: {
    // Required for app/global-not-found.tsx. This app's root layout lives at
    // [locale]/layout.tsx (a dynamic top-level segment, not a plain
    // app/layout.tsx), which Next.js can't compose a single 404 route
    // through on its own — see app/global-not-found.tsx for the full
    // explanation. Confirmed necessary: a sibling [locale]/not-found.tsx was
    // tried first, and Turbopack hung indefinitely compiling the synthetic
    // /_not-found route for any unmatched URL; removing that file and
    // relying on this flag + global-not-found.tsx instead resolved the same
    // requests in well under a second (as opposed to a notFound() call
    // thrown from within an already-matched (apps) page, which
    // (apps)/not-found.tsx handles fine on its own, navbar included).
    globalNotFound: true,
    serverComponentsHmrCache: false,
    ...(process.platform === "win32" ? { cpus: 1 } : {}),
  },
  // Lets the client detect when it's talking to a server from a different
  // build (e.g. after a production redeploy) and force a hard navigation
  // instead of failing with "Failed to find Server Action" — see
  // docker-build.sh for how this is set at build time.
  deploymentId: process.env.NEXT_DEPLOYMENT_ID,
  webpack: (config, { dev }) => {
    // Only disable source maps in development
    if (dev) {
      config.devtool = false;
    } else if (process.platform === "win32") {
      // On Windows, concurrent multi-compiler emitAssets (client/server/edge + NextTypesPlugin)
      // can hit transient EPERM on mkdir when a directory is simultaneously created or scanned.
      config.plugins = config.plugins || [];
      config.plugins.push({
        apply(compiler: {
          hooks: { emit: { tap: (name: string, fn: () => void) => void } };
          outputFileSystem?: Record<string, any>;
        }) {
          compiler.hooks.emit.tap("WinSafeMkdirPlugin", () => {
            const ofs = compiler.outputFileSystem;
            if (!ofs || typeof ofs.mkdir !== "function" || ofs.__winSafeMkdirPatched) {
              return;
            }
            ofs.__winSafeMkdirPatched = true;
            const origMkdir = ofs.mkdir.bind(ofs);
            ofs.mkdir = (
              dirPath: string,
              optsOrCb: Record<string, unknown> | ((err: NodeJS.ErrnoException | null, ...rest: unknown[]) => void),
              maybeCb?: (err: NodeJS.ErrnoException | null, ...rest: unknown[]) => void,
            ) => {
              const hasOpts = typeof optsOrCb !== "function";
              const cb = (hasOpts ? maybeCb : optsOrCb) as (
                err: NodeJS.ErrnoException | null,
                ...rest: unknown[]
              ) => void;
              const opts = hasOpts ? optsOrCb : undefined;
              const attempt = (retries: number) => {
                const handler = (err: NodeJS.ErrnoException | null, ...rest: unknown[]) => {
                  if (err && err.code === "EPERM" && retries > 0) {
                    const checkStat = typeof ofs.stat === "function" ? ofs.stat.bind(ofs) : null;
                    if (checkStat) {
                      checkStat(dirPath, (statErr: NodeJS.ErrnoException | null, stats: { isDirectory?: () => boolean } | undefined) => {
                        if (!statErr && stats?.isDirectory?.()) {
                          const recursive = Boolean(opts && typeof opts === "object" && (opts as { recursive?: boolean }).recursive);
                          if (recursive) {
                            cb(null);
                          } else {
                            cb(Object.assign(new Error(`EEXIST: file already exists, mkdir '${dirPath}'`), { code: "EEXIST" }));
                          }
                        } else {
                          setTimeout(() => attempt(retries - 1), 30);
                        }
                      });
                      return;
                    }
                    setTimeout(() => attempt(retries - 1), 30);
                    return;
                  }
                  cb(err, ...rest);
                };
                if (opts !== undefined) {
                  origMkdir(dirPath, opts, handler);
                } else {
                  origMkdir(dirPath, handler);
                }
              };
              attempt(10);
            };
          });
        },
      });
    }
    return config;
  },
};

const withNextIntl = createNextIntlPlugin();
export default withNextIntl(nextConfig);
