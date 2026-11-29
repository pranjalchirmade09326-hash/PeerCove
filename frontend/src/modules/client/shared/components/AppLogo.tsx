import { cn } from "@/lib/utils";

export function AppLogo({
  size = 32,
  variant = "icon",
  className,
}: {
  /** Width/height in px. Default 32 (matches the main app sidebar's size-8 badge). */
  size?: number;
  /** "icon" renders the square PeerCove emblem; "full" renders the full lockup with tagline. */
  variant?: "icon" | "full";
  className?: string;
}) {
  if (variant === "full") {
    return (
      // eslint-disable-next-line @next/next/no-img-element
      <img
        src="/peercove-logo-full.jpg"
        alt="PeerCove — Connect • Care • Support"
        width={size}
        height={Math.round(size * (1024 / 768))}
        className={cn("shrink-0 rounded-2xl object-contain bg-white", className)}
      />
    );
  }

  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src="/peercove-logo.png"
      alt="PeerCove"
      width={size}
      height={size}
      className={cn("shrink-0 rounded-xl object-contain bg-white", className)}
    />
  );
}
