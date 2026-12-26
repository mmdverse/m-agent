import { build } from 'esbuild';

// Self-contained CLI: no runtime node_modules needed (Termux / minimal installs).
await build({
  entryPoints: ['src/cli.ts'],
  bundle: true,
  platform: 'node',
  format: 'esm',
  target: 'node18',
  outfile: 'dist/cli.js',
  logLevel: 'info',
});
