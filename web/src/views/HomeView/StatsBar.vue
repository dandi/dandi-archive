<template>
  <div class="d-flex justify-center">
    <template
      v-for="(stat, i) in stats"
      :key="stat.name"
    >
      <v-divider
        v-if="i > 0"
        vertical
        class="mx-4 mx-sm-8"
      />
      <SingleStat
        :name="stat.name"
        :value="stat.value"
        :description="stat.description"
        :href="stat.href"
      />
    </template>
  </div>
</template>

<script setup lang="ts">
import { ref, computed } from 'vue';
import { filesize } from 'filesize';
import { dandiRest } from '@/rest';
import SingleStat from '@/views/HomeView/SingleStat.vue';

const dandisets = ref(0);
const users = ref(0);
const size = ref(0);

const stats = computed(() => [
  {
    name: 'Dandisets',
    value: dandisets.value.toLocaleString('en-US'),
    description: 'A DANDI dataset including files and dataset-level metadata',
    href: '/dandiset',
  },
  { name: 'Users', value: users.value.toLocaleString('en-US') },
  { name: 'Total data size', value: filesize(size.value, { round: 1, base: 10, standard: 'si' }) },
]);

dandiRest.stats().then((data) => {
  dandisets.value = data.dandiset_count;
  users.value = data.user_count;
  size.value = data.size;
});
</script>
