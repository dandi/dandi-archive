<template>
  <v-footer class="text-body-2 border-t py-8">
    <v-container class="py-0">
      <CookieBanner />
      <v-row>
        <v-col
          cols="12"
          sm="4"
        >
          <div class="font-weight-medium mb-2">
            The DANDI Archive
          </div>
          <div class="text-medium-emphasis">
            &copy; 2019–{{ currentYear }} The DANDI Team
          </div>
          <div class="text-medium-emphasis mb-2">
            Version
            <a
              class="version-link text-medium-emphasis"
              :href="githubLink"
              target="_blank"
              rel="noopener"
            >{{ version }}</a>
          </div>
          <template
            v-for="(link, i) in ABOUT_LINKS"
            :key="link.text"
          >
            <span
              v-if="i > 0"
              class="text-disabled mx-1"
            >·</span>
            <a
              :href="link.href"
              target="_blank"
              rel="noopener"
              class="text-light-blue-darken-3 text-decoration-none"
            >{{ link.text }}</a>
          </template>
        </v-col>
        <v-col
          v-for="group in LINK_GROUPS"
          :key="group.title"
          cols="12"
          sm="4"
        >
          <div class="font-weight-medium mb-2">
            {{ group.title }}
          </div>
          <a
            v-for="link in group.links"
            :key="link.text"
            :href="link.href"
            target="_blank"
            rel="noopener"
            class="d-block text-light-blue-darken-3 text-decoration-none mb-1"
          >{{ link.text }}</a>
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

const ABOUT_LINKS = [
  { text: 'Terms', href: `${dandiDocumentationUrl}/terms-policies/terms/` },
  { text: 'Policies', href: `${dandiDocumentationUrl}/terms-policies/policies/` },
  { text: 'Code of Conduct', href: 'https://github.com/dandi/dandi-archive/blob/master/CODE_OF_CONDUCT.md' },
];

const LINK_GROUPS = [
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
