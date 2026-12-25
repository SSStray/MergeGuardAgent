import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}", "./lib/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: [
          "Inter",
          "-apple-system",
          "BlinkMacSystemFont",
          '"SF Pro Text"',
          '"PingFang SC"',
          '"Hiragino Sans GB"',
          '"Noto Sans CJK SC"',
          '"Microsoft YaHei"',
          "sans-serif"
        ],
        mono: [
          '"JetBrains Mono"',
          '"SFMono-Regular"',
          "ui-monospace",
          "SFMono-Regular",
          "Menlo",
          "Consolas",
          "monospace"
        ]
      },
      colors: {
        ink: "#141413",
        panel: "#F7F7F5",
        line: "#E5E5E0",
        accent: "#18181B",
        warn: "#9A5B13",
        teal: {
          50: "#F4F4F1",
          100: "#EAEAE5",
          200: "#DADAD3",
          300: "#C2C2B9",
          400: "#8F8F86",
          500: "#575751",
          600: "#343430",
          700: "#18181B",
          800: "#111113",
          900: "#09090B"
        }
      }
    }
  },
  plugins: []
};

export default config;
