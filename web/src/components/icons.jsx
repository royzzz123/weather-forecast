// Line icons (16px grid, currentColor). designs.here ships no icon set, so these stay minimal
// and inherit colour from the surrounding text tokens.
const P = {
  sidebar: "M2.5 3.5h11v9h-11zM6 3.5v9",
  overview: "M2.5 2.5h4.5v4.5H2.5zM9 2.5h4.5v4.5H9zM2.5 9h4.5v4.5H2.5zM9 9h4.5v4.5H9z",
  region: "M8 14s4.5-4.2 4.5-7.5a4.5 4.5 0 0 0-9 0C3.5 9.8 8 14 8 14zM8 8a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3z",
  skill: "M2.5 13.5h11M4 11l3-4 2.5 2.5L13 4.5",
  prices: "M9 1.5 3.5 9h4L7 14.5 12.5 7h-4z",
  quality: "M8 1.8 13 3.7v4c0 3-2.2 5.3-5 6.5-2.8-1.2-5-3.5-5-6.5v-4zM5.8 8l1.6 1.6L10.5 6.5",
  search: "M7 12a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM10.6 10.6l3.4 3.4",
  close: "M4 4l8 8M12 4l-8 8",
};

export function Icon({ name, size = 16, title }) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4"
         strokeLinecap="round" strokeLinejoin="round" aria-hidden={title ? undefined : true} role={title ? "img" : undefined}>
      {title && <title>{title}</title>}
      <path d={P[name]} />
    </svg>
  );
}
