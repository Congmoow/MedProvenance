import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./styles/base.css";
import "./styles/workspace.css";
import "./styles/evidence.css";
import "./styles/viewer.css";
import "./styles/display.css";
import "./styles/portal.css";

export const metadata: Metadata = {
  title: "MedProvenance · 医学影像审阅门户",
  description: "审阅固定版本、查看科研影像、核对发布回执与实验输入。",
  icons: { icon: "/layers.svg" },
  referrer: "no-referrer",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="zh-CN" suppressHydrationWarning>
      <body>{children}</body>
    </html>
  );
}
