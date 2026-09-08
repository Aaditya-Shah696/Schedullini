// design tokens: colors/spacing/radius/font-size distilled from what's already in use across the app
export const theme = {
  color: {
    brand: "#ff5f05",
    brandHover: "#d94f00",
    brandTint: "#fff5ee",
    white: "#fff",
    black: "#000",

    text: {
      primary: "#222",
      secondary: "#333",
      body: "#555",
      muted: "#666",
      subtle: "#777",
      faint: "#888",
      faintest: "#999",
    },

    border: {
      strong: "#ccc",
      default: "#ddd",
      light: "#e3e3e3",
      lighter: "#e8e8e8",
      lightest: "#eee",
    },

    surface: {
      base: "#fff",
      subtle: "#f8f9fa",
      raised: "#f5f5f5",
      hover: "#f2f2f2",
    },

    info: { fg: "#1b6bd8", bg: "#eef5ff", bgAlt: "#f4f8fe", border: "#cfe0f5", hoverBg: "#f0f6ff" },
    danger: { fg: "#b32222", bg: "#fdeaea", border: "#f2c4c4" },
    warning: { fg: "#9a5b00", fgStrong: "#7a5000", bg: "#fdf2df", bgAlt: "#fdf3e3", border: "#f2d9a0" },
    success: { fg: "#1e7a44", bg: "#e7f7ee" },
  },

  // 4px grid — covers the padding/margin/gap values already in use (4-20px)
  space: (n: number) => `${n * 4}px`,

  radius: {
    sm: "4px", // small chips, inputs
    md: "5px", // the dominant value across buttons/cards/columns
    lg: "8px", // modals, larger cards
    pill: "18px", // send button, pill badges
  },

  // 11/12/13/14px cover the vast majority of usage; 16-24 for headings/emphasis.
  fontSize: {
    xs: "11px",
    sm: "12px",
    base: "13px",
    md: "14px",
    lg: "16px",
    xl: "18px",
    xxl: "20px",
    display: "24px",
  },

  focusRing: "0 0 0 2px #fff, 0 0 0 4px #1b6bd8",
} as const;

export type AppTheme = typeof theme;
