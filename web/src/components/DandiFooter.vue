<template>
  <v-footer class="text-body-2 border-t py-4">
    <v-container class="py-0">
      <CookieBanner />
      <v-row>
        <v-col
          v-for="group in LINK_GROUPS"
          :key="group.title"
          cols="12"
          sm="4"
        >
          <div class="font-weight-medium mb-1">
            {{ group.title }}
          </div>
          <div
            v-if="group.showVersion"
            class="text-medium-emphasis"
          >
            &copy; 2019–{{ currentYear }} The DANDI Team
            <span class="text-disabled mx-1">·</span>
            Version
            <a
              class="version-link text-medium-emphasis"
              :href="githubLink"
              target="_blank"
              rel="noopener"
            >{{ version }}</a>
          </div>
          <div class="d-flex flex-wrap">
            <span
              v-for="(link, i) in group.links"
              :key="link.text"
              class="text-no-wrap"
            >
              <a
                :href="link.href"
                target="_blank"
                rel="noopener"
                class="text-light-blue-darken-3 text-decoration-none"
              >{{ link.text }}</a>
              <span
                v-if="i < group.links.length - 1"
                class="text-disabled mx-1"
              >·</span>
            </span>
          </div>
        </v-col>
      </v-row>
    </v-container>
  </v-footer>
</template>

<script setup lang="ts">
import CookieBanner from './CookieBanner.vue';
import { dandiDocumentationUrl } from '@/utils/constants';

const version = import.meta.env.VITE_APP_VERSION;
const githubLink = import.meta.env.VITE_APP_GIT_REVISION ? `https://github.com/dandi/dandi-archive/commit/${import.meta.env.VITE_APP_GIT_REVISION}` : 'https://github.com/dandi/dandi-archive';
const currentYear = new Date().getFullYear();

const LINK_GROUPS = [
  {
    title: 'The DANDI Archive',
    showVersion: true,
    links: [
      { text: 'Terms', href: `${dandiDocumentationUrl}/terms-policies/terms/` },
      { text: 'Policies', href: `${dandiDocumentationUrl}/terms-policies/policies/` },
      { text: 'Code of Conduct', href: 'https://github.com/dandi/dandi-archive/blob/master/CODE_OF_CONDUCT.md' },
    ],
  },
  {
    title: 'Funding / In-Kind Support',
    links: [
      { text: 'BRAIN Initiative', href: 'https://braininitiative.nih.gov/' },
      { text: 'NIMH', href: 'https://www.nimh.nih.gov/index.shtml' },
      { text: 'AWS Open Dataset', href: 'https://registry.opendata.aws/dandiarchive/' },
      { text: 'This site is powered by Netlify', href: 'https://netlify.com' },
    ],
  },
  {
    title: 'Support',
    links: [
      { text: 'Send an email', href: 'mailto:help@dandiarchive.org' },
      { text: 'File an issue', href: 'https://github.com/dandi/helpdesk/issues/new/choose' },
    ],
  },
];
</script>
