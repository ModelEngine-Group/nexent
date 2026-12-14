# Pages and localization

- User-facing pages participate in `[locale]` routing. Vite discovers each `page.tsx` under `frontend/app/[locale]` and the SPA registers it with React Router. Use kebab-case for new route segments.
- Make `page.tsx` express the page as a whole. Keep the overall structure, the composition of its main sections, and page-wide interactions visible there. For example, a tabbed page can define its tabs and manage tab switching in `page.tsx` while composing their content.
- Keep straightforward page-specific content inline. Extract a section into a feature component when its complexity, reuse, or need for independent testing justifies a separate component. A page that can be expressed directly in `page.tsx` needs no separate page component.
- Prefer nested layouts to passing layout state through many levels.
- Use existing `react-i18next` / i18next integration. Inspect `frontend/app/[locale]/i18n.tsx`, locale providers, and nearby routes. The project does not declare `next-intl`; do not copy the former Cursor import example.
- Client components use `useTranslation` and descriptive feature/namespace keys. The SPA locale provider loads the language resources for each route.
- Fetch page data in client hooks using the existing shared-query conventions.
- Provide loading/error states, keep page-specific state local, and use Context/custom hooks for shared state.
- Maintain localized document metadata in the SPA shell and use the branding provider for the tab title and icon. Preserve responsive layout and log through `frontend/lib/logger.ts`.
