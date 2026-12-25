import { defineConfig } from 'vitest/config';

const external = process.env.M_AGENT_EXTERNAL_NETWORK_TESTS === '1';

export default defineConfig({
  test: {
    include: external ? ['test/**/*.test.ts'] : ['test/**/*.test.ts', '!test/external/**'],
    exclude: ['**/node_modules/**', '**/dist/**', ...(external ? [] : ['test/external/**'])],
    testTimeout: 30000,
    hookTimeout: 30000,
    pool: 'forks',
    poolOptions: { forks: { singleFork: false } },
  },
});
