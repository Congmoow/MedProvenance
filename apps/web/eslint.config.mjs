import { defineConfig, globalIgnores } from "eslint/config";
import react from "@eslint-react/eslint-plugin";
import next from "@next/eslint-plugin-next";
import accessibility from "eslint-plugin-jsx-a11y-x";
import hooks from "eslint-plugin-react-hooks";
import imports from "eslint-plugin-import-x";
import ts from "typescript-eslint";

const components = ["**/*.tsx", "**/*.jsx"];
const config = defineConfig(
  globalIgnores([".next/**", "out/**", "node_modules/**", "next-env.d.ts", "src/lib/api-schema.d.ts"]),
  { files: ["**/*.{ts,tsx,mts,cts}"], extends: ts.configs.recommended },
  {
    files: components,
    extends: [react.configs["recommended-typescript"]],
    rules: {
      // 保留表示业务动作的状态更新函数名和引用名，不强制使用统一前后缀。
      "@eslint-react/use-state": "off",
      "@eslint-react/naming-convention-ref-name": "off",
    },
  },
  {
    files: ["**/*.{js,mjs,jsx,ts,tsx,mts,cts}"],
    plugins: {
      "@next/next": next.flatConfig.coreWebVitals.plugins["@next/next"],
      "react-hooks": hooks,
      "import-x": imports,
      "jsx-a11y": accessibility,
    },
    rules: {
      ...next.flatConfig.coreWebVitals.rules,
      "react-hooks/rules-of-hooks": "error",
      "react-hooks/exhaustive-deps": "warn",
      "import-x/no-anonymous-default-export": "warn",
      "jsx-a11y/alt-text": ["warn", {elements: ["img"], img: ["Image"]}],
      "jsx-a11y/aria-props": "warn",
      "jsx-a11y/aria-proptypes": "warn",
      "jsx-a11y/aria-unsupported-elements": "warn",
      "jsx-a11y/role-has-required-aria-props": "warn",
      "jsx-a11y/role-supports-aria-props": "warn",
    },
  },
);

export default config;
