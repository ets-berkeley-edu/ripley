<template>
  <v-container
    v-if="!contextStore.isLoading"
    class="background-deep-space h-100 mb-2 pt-1 px-6"
    fill-height
    fluid
  >
    <v-row class="sr-only">
      <v-col>
        <Header1 id="page-title" text="Welcome" />
      </v-col>
    </v-row>
    <v-row v-if="showLatestJobAlert" class="pt-3" no-gutters>
      <v-col>
        <v-alert
          v-model="showLatestJobAlert"
          closable
          color="white"
          density="compact"
          role="none"
          rounded
          variant="outlined"
        >
          <template #title>
            <div class="align-center d-flex">
              <div class="mr-2">
                <SpinnerWithinButton
                  v-if="latestJob.isRunning"
                  class="mb-1"
                  color="green"
                  :size="20"
                />
                <v-icon
                  v-if="!latestJob.isRunning"
                  :color="latestJob.iconColor"
                  :icon="latestJob.icon"
                />
              </div>
              <div>
                {{ latestJob.description }}
              </div>
            </div>
          </template>
        </v-alert>
      </v-col>
    </v-row>
    <v-row
      align="start"
      :class="{'mt-1': showLatestJobAlert}"
      justify="center"
    >
      <v-col>
        <v-card v-if="jobSchedule">
          <v-card-title>
            <div class="align-start d-flex ml-2 mt-6">
              <div class="mr-4 mt-1">
                <v-icon
                  color="primary"
                  :icon="mdiDesktopClassic"
                  size="large"
                />
              </div>
              <div>
                <h2>MU-TH-UR 6000</h2>
                <div class="text-grey-darken-2 text-subtitle-2">
                  A job schedule can be modified when the job is disabled.
                </div>
                <v-checkbox
                  id="dry-run-checkbox"
                  v-model="isDryRun"
                  class="dry-run-checkbox"
                  hide-details
                  label="Dry run"
                />
              </div>
              <v-spacer />
              <div>
                <v-img
                  id="ripley-with-cat-img"
                  alt="Ripley with cat"
                  aria-label="Ripley with cat"
                  class="float-right rounded-lg"
                  :src="ripleyWithCat"
                  width="160"
                />
              </div>
            </div>
          </v-card-title>
          <v-card-text>
            <div v-if="jobSchedule.jobs.length">
              <div
                v-for="(job, index) in jobSchedule.jobs"
                :key="job.id"
                class="pa-2"
                :class="{'bg-striped-row': index % 2}"
              >
                <div class="align-center d-flex flex-wrap">
                  <div class="pr-3">
                    <div v-if="!isRunning(job.key)">
                      <v-btn
                        :id="`run-job-${job.key}`"
                        :aria-label="`Run job ${job.key}`"
                        density="compact"
                        icon
                        size="large"
                        @click="runJob(job)"
                      >
                        <v-icon color="success" :icon="mdiPlay" size="large" />
                      </v-btn>
                    </div>
                    <div v-if="isRunning(job.key)">
                      <v-progress-circular
                        color="warning"
                        indeterminate
                        size="32"
                        width="4"
                      />
                    </div>
                  </div>
                  <div>
                    <h3>
                      <label :for="`run-job-${job.key}`">{{ job.name }}</label>
                    </h3>
                  </div>
                  <div class="ml-auto pr-3">
                    <DisableJobToggle
                      :key="job.disabled"
                      class="float-right"
                      :job="job"
                      :is-running="isRunning(job.key)"
                      :on-change="toggleDisabled"
                    />
                  </div>
                </div>
                <div class="ml-12">
                  <div class="pr-2" v-html="job.description" />
                  <div class="align-center d-flex mt-1">
                    <div class="mb-1">
                      <label v-if="job.schedule.type === 'day_at'" :for="`edit-job-schedule-${job.key}`">
                        Daily at {{ job.schedule.value.replaceAll(',', ', ') }} (UTC)
                      </label>
                      <label v-if="job.schedule.type !== 'day_at'" :for="`edit-job-schedule-${job.key}`">
                        Every {{ job.schedule.value }} {{ job.schedule.type }}
                      </label>
                    </div>
                    <div class="edit-job-schedule-btn">
                      <v-btn
                        :id="`edit-job-schedule-${job.key}`"
                        :aria-label="`Edit job schedule ${job.key}`"
                        density="comfortable"
                        :disabled="!job.disabled || isRunning(job.key)"
                        :icon="mdiPlaylistEdit"
                        variant="text"
                        @click.stop="scheduleEditOpen(job)"
                      />
                    </div>
                  </div>
                </div>
              </div>
            </div>
            <div v-if="!jobSchedule.jobs.length" id="message-when-zero-jobs" class="pa-4 text-no-wrap title">
              No jobs
            </div>
          </v-card-text>
        </v-card>
        <v-dialog v-model="editJobDialog" max-width="400px" persistent>
          <v-card>
            <v-card-title>
              <span class="headline">{{ get(editJob, 'name') }} Schedule</span>
            </v-card-title>
            <v-card-text>
              <v-container v-if="editJob">
                <v-row>
                  <v-col cols="12" sm="6" class="d-flex align-center">
                    <label for="job-schedule-select" class="pr-2">Type:</label>
                    <select
                      id="job-schedule-select"
                      v-model="editJob.schedule.type"
                      autocomplete="off"
                      @change="editJob.schedule.value = ''"
                    >
                      <option
                        v-for="(option, index) in ['day_at', 'minutes', 'seconds']"
                        :key="index"
                        :value="option"
                      >
                        {{ option }}
                      </option>
                    </select>
                  </v-col>
                  <v-col cols="12" sm="6" class="d-flex align-center">
                    <v-text-field
                      v-model="editJob.schedule.value"
                      :autocomplete="editJob.schedule.type === 'day_at' ? 'on' : 'off'"
                      density="compact"
                      hide-details
                      required
                      :suffix="editJob.schedule.type === 'day_at' ? 'UTC' : ''"
                      :type="editJob.schedule.type === 'day_at' ? 'text' : 'number'"
                    />
                  </v-col>
                </v-row>
              </v-container>
            </v-card-text>
            <v-card-actions>
              <v-spacer />
              <v-btn
                color="blue darken-1"
                text
                @click="scheduleEditCancel"
              >
                Cancel
              </v-btn>
              <v-btn
                color="blue darken-1"
                :disabled="disableScheduleSave"
                variant="text"
                @click="scheduleEditSave"
              >
                Save
              </v-btn>
            </v-card-actions>
          </v-card>
        </v-dialog>
      </v-col>
      <v-col>
        <div class="pb-1">
          <ToolPortfolio :v-card-class="`pl-2 elevation-0`" />
        </div>
        <JobHistory
          v-if="jobHistory"
          class="mt-6"
          :job-history="jobHistory"
          :refreshing="refreshing"
        />
        <NostromoCrew class="mt-6" />
        <Hypersleep class="mt-6" />
      </v-col>
    </v-row>
  </v-container>
</template>

<script lang="ts" setup>
import {cloneDeep, concat, each, filter, find, get, isNil, partition} from 'lodash'
import {computed, onMounted, onUnmounted, ref} from 'vue'
import {mdiDesktopClassic, mdiMessageAlert, mdiPlay, mdiPlaylistEdit, mdiStar} from '@mdi/js'
import moment from 'moment'
import DisableJobToggle from '@/components/job/DisableJobToggle.vue'
import Header1 from '@/components/utils/Header1.vue'
import Hypersleep from '@/components/standalone/Hypersleep.vue'
import JobHistory from '@/components/job/JobHistory.vue'
import NostromoCrew from '@/components/standalone/NostromoCrew.vue'
import ripleyWithCat from '@/assets/images/ripley-with-cat.png'
import SpinnerWithinButton from '@/components/utils/SpinnerWithinButton.vue'
import ToolPortfolio from '@/components/standalone/ToolPortfolio.vue'
import type {Job, JobRunSummary} from '@/lib/types'
import {alertScreenReader} from '@/utils'
import {getJobHistory, getJobSchedule, setJobDisabled, startJob, updateJobSchedule} from '@/api/job'
import {useContextStore} from '@/stores/context'

const contextStore = useContextStore()
const disableScheduleSave = ref(false)
const editJob = ref()
const editJobDialog = ref(false)
const isDryRun = ref(false)
const jobHistory = ref()
const jobSchedule = ref<{jobs: any[]}>()
const latestJob = computed(() => {
  let description: string = ''
  let icon: string | undefined = undefined
  let iconColor: string | undefined = undefined
  const runningJobs = filter(jobHistory.value, ['finishedAt', null]) || []
  if (runningJobs.length) {
    description = ''
    each(runningJobs, job => {
      description += `${job.jobKey} started ${moment(job.startedAt).fromNow()}. `
    })
  } else {
    const job = jobHistory.value[0]
    const finishedAt = moment(job.finishedAt).fromNow()
    description = `${job.jobKey} ${job.failed ? 'failed' : 'finished'} ${finishedAt}.`
    icon = job.failed ? mdiMessageAlert : mdiStar
    iconColor = job.failed ? 'error' : 'green'
  }
  return {
    description,
    icon,
    iconColor,
    isRunning: runningJobs.length
  }
})
const refresher = ref()
const refreshing = ref(false)
const showLatestJobAlert = ref(false)

onMounted(() => {
  getJobSchedule().then(data => {
    jobSchedule.value = data
    refresh(true).then(() => {
      contextStore.loadingComplete()
    })
  })
})

onUnmounted(() => {
  clearTimeout(refresher.value)
})

const isRunning = jobKey => {
  return !!find(jobHistory.value, h => h.jobKey === jobKey && !h.finishedAt)
}

const refresh = (quietly) => {
  refreshing.value = true
  return getJobHistory().then(data => {
    const partitions = partition(data, (j: JobRunSummary) => j.finishedAt)
    jobHistory.value = concat(partitions[1], partitions[0])
    if (isNil(showLatestJobAlert.value) && jobHistory.value.length > 1) {
      // Set this flag only once: when jobHistory is non-empty. The flag is set to false when user closes the alert.
      showLatestJobAlert.value = true
    }
    refreshing.value = false
    if (!quietly) {
      alertScreenReader('Job History refreshed')
    }
    scheduleRefresh()
  })
}

const runJob = job => {
  jobHistory.value.unshift({
    jobKey: job.key,
    failed: false,
    startedAt: moment()
  })
  startJob(job.key, {isDryRun: isDryRun.value}).then(() => {})
  const jobName = find(jobSchedule.value!.jobs, ['key', job.key]).name
  // eslint-disable-next-line no-console
  console.log(`TODO: this.snackbarOpen(${jobName} job started)`)
}

const scheduleEditCancel = () => {
  editJob.value = undefined
  editJobDialog.value = false
  alertScreenReader('Cancelled')
}

const scheduleEditOpen = job => {
  editJob.value = cloneDeep(job)
  editJobDialog.value = true
  alertScreenReader(`Opened dialog to edit job ${job.name}`)
}

const scheduleEditSave = () => {
  updateJobSchedule(
    editJob.value.id,
    editJob.value.schedule.type,
    editJob.value.schedule.value
  ).then(() => {
    const match = find(jobSchedule.value!.jobs, ['id', editJob.value.id])
    match.schedule = editJob.value.schedule
    editJob.value = undefined
    editJobDialog.value = false
    alertScreenReader(`Job '${match.name}' was updated.`)
  })
}

const scheduleRefresh = () => {
  clearTimeout(refresher.value)
  refresher.value = setTimeout(refresh, 5000)
}

const toggleDisabled = (job, isDisabled: boolean) => {
  setJobDisabled(job.id, isDisabled).then((data: Job) => {
    job.disabled = data.disabled
    alertScreenReader(`Job '${job.name}' ${job.disabled ? 'disabled' : 'enabled'}`)
  })
}
</script>

<style scoped>
.background-deep-space {
  background: url('@/assets/images/deep-space-background-tile.png') repeat;
}
.bg-striped-row {
  background-color: #d9edf7;
}
.dry-run-checkbox {
  margin: -10px 0 0 -10px;
}
.edit-job-schedule-btn {
  margin-top: -0.5rem;
  padding: 6px 8px;
}
</style>
