import type { Metadata } from "next";
import { Libre_Bodoni, Public_Sans, IBM_Plex_Mono } from "next/font/google";
import "./globals.css";

const libreBodoni = Libre_Bodoni({
  subsets: ["latin"],
  variable: "--font-display",
});
const publicSans = Public_Sans({
  subsets: ["latin"],
  variable: "--font-ui",
});
const ibmPlexMono = IBM_Plex_Mono({
  weight: ["400", "500"],
  subsets: ["latin"],
  variable: "--font-mono",
});

export const metadata: Metadata = {
  title: "Agency Studio",
  description: "A calm writing studio for agency-in-a-box",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html
      lang="en"
      className={`${libreBodoni.variable} ${publicSans.variable} ${ibmPlexMono.variable}`}
    >
      <body>{children}</body>
    </html>
  );
}
