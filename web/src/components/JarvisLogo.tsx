interface JarvisLogoProps {
  size?: number;
  className?: string;
}

/** Marque Jarvis : un J tracé d'un seul trait. Même dessin que public/favicon.svg. */
export function JarvisLogo({ size = 28, className }: JarvisLogoProps) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 64 64"
      width={size}
      height={size}
      className={className ? `jarvis-logo ${className}` : "jarvis-logo"}
      aria-hidden="true"
      focusable="false"
    >
      <rect className="jarvis-logo__tile" width="64" height="64" rx="14" />
      <path
        className="jarvis-logo__mark"
        d="M41 15v23.5a10.5 10.5 0 0 1-21 0V37"
        fill="none"
        strokeWidth="7"
        strokeLinecap="square"
      />
    </svg>
  );
}
