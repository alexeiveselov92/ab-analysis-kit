// @ts-check
import { defineConfig } from 'astro/config';
import starlight from '@astrojs/starlight';

// https://astro.build/config
export default defineConfig({
  site: 'https://abkit.pipelab.dev',
  integrations: [
    starlight({
      title: 'abkit',
      description:
        'Declarative A/B experiment analysis in SQL + YAML. Watch the cumulative effect and its confidence interval converge, then read a WIN / LOSE / FLAT / INCONCLUSIVE verdict.',
      logo: { src: './src/assets/logomark.svg', alt: 'abkit' },
      favicon: '/favicon.svg',
      // The picture a chat shows for a shared docs link (the landing sets its own).
      head: [
        { tag: 'meta', attrs: { property: 'og:image', content: 'https://abkit.pipelab.dev/og.png' } },
        { tag: 'meta', attrs: { property: 'og:image:width', content: '1200' } },
        { tag: 'meta', attrs: { property: 'og:image:height', content: '630' } },
      ],
      customCss: ['./src/styles/brand.css'],
      // Brand uses dark terminal surfaces everywhere — keep code blocks dark on both themes.
      expressiveCode: {
        themes: ['github-dark'],
        // The docs use a ```jinja2 fence (the assignment macro); Shiki bundles it as "jinja".
        shiki: { langAlias: { jinja2: 'jinja' } },
      },
      social: [
        { icon: 'github', label: 'GitHub', href: 'https://github.com/alexeiveselov92/ab-analysis-kit' },
      ],
      sidebar: [
        { label: 'Overview', link: '/overview/' },
        {
          label: 'Getting Started',
          items: [
            { label: 'Installation', link: '/getting-started/installation/' },
            { label: 'Quickstart', link: '/getting-started/quickstart/' },
            { label: 'Connect your AI agent', link: '/getting-started/ai-agents/' },
          ],
        },
        {
          label: 'Guides',
          items: [
            { label: 'Configuration', link: '/guides/configuration/' },
            { label: 'Experiments', link: '/guides/experiments/' },
            { label: 'Metrics', link: '/guides/metrics/' },
            { label: 'Compute methods', link: '/guides/compute-methods/' },
            { label: 'Databases', link: '/guides/databases/' },
            { label: 'Reading a readout', link: '/guides/reading-a-readout/' },
            { label: 'Explore cockpit', link: '/guides/explore/' },
            { label: 'Dashboard', link: '/guides/dashboard/' },
            { label: 'Validate — A/A matrix', link: '/guides/validate/' },
            { label: 'Sequential analysis', link: '/guides/sequential/' },
            { label: 'Planning', link: '/guides/plan/' },
            { label: 'Agents over MCP', link: '/guides/mcp/' },
            { label: 'Exploring locally', link: '/guides/local/' },
            { label: 'Hosting (abk serve)', link: '/guides/serve/' },
            { label: 'Visualizing results', link: '/guides/visualizing-results/' },
            { label: 'Notification channels', link: '/guides/notification-channels/' },
          ],
        },
        {
          label: 'Reference',
          items: [
            { label: 'CLI', link: '/reference/cli/' },
            { label: 'Internal tables', link: '/reference/internal-tables/' },
            { label: 'Legacy method catalogue', link: '/reference/legacy-method-catalogue/' },
          ],
        },
        { label: 'Examples', link: '/examples/' },
        {
          label: 'Development',
          items: [
            { label: 'Architecture', link: '/development/architecture/' },
            { label: '· statistics', link: '/development/architecture-stats/' },
            { label: '· pipeline', link: '/development/architecture-pipeline/' },
            { label: '· decision layer', link: '/development/architecture-decisions/' },
            { label: '· surfaces', link: '/development/architecture-surfaces/' },
            { label: '· app layer', link: '/development/architecture-serve/' },
            { label: '· agent guides', link: '/development/architecture-agent/' },
            { label: '· history', link: '/development/architecture-history/' },
            { label: '· milestones', link: '/development/architecture-milestones/' },
            { label: 'Contributing', link: '/development/contributing/' },
          ],
        },
        { label: 'Changelog', link: '/changelog/' },
      ],
    }),
  ],
});
