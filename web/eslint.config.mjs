import nextVitals from "eslint-config-next/core-web-vitals";

const config = [
  ...nextVitals,
  { ignores: [".next/**", "node_modules/**", "test-results/**", "playwright-report/**", "lib/api-types.ts", "next-env.d.ts"] },
];

export default config;
