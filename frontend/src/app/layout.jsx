import "./globals.css";
import Shell from "../components/Shell";
export const metadata = { title: "Newspaper Intelligence Platform" };
export default function Layout({ children }) {
  return (
    <html lang="en">
      <body>
        <Shell>{children}</Shell>
      </body>
    </html>
  );
}
