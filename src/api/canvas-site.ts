import moment from 'moment-timezone'
import {each} from 'lodash'
import utils from '@/api/api-utils'
import {CanvasSite, HasCanvasSite, HasJobStatus, Job} from '@/lib/types'

export function getCanvasSite(canvasSiteId: number, redirectOnError?: boolean) {
  return utils.get(`/api/canvas_site/${canvasSiteId}`, redirectOnError)
}

export function getRoster(canvasSiteId: number, redirectOnError?: boolean) {
  return utils.get(`/api/canvas_site/${canvasSiteId}/roster`, redirectOnError)
}

export function exportRoster(canvasSiteId: number) {
  return utils.downloadViaGet(
    `/api/canvas_site/${canvasSiteId}/export_roster`,
    `course_${canvasSiteId}_rosters-${moment().format('YYYY-MM-DD_hhmmss')}.csv`
  )
}

export function getCourseProvisioningMetadata() {
  return utils.get('/api/canvas_site/provision')
}

export function courseCreate(
  adminActingAs: string,
  adminBySectionIds: string[],
  adminTermSlug: string,
  sectionIds: string[],
  siteAbbreviation: string,
  siteName: string,
  termSlug: string
) {
  return utils.post('/api/canvas_site/provision/create', {
    adminActingAs,
    adminBySectionIds,
    adminTermSlug,
    sectionIds,
    siteAbbreviation,
    siteName,
    termSlug
  })
}

export function createProjectSite(name: string) {
  return utils.post<CanvasSite>('/api/canvas_site/project_site/create',{name})
}

export function courseProvisionJobStatus(jobId: number) {
  return utils.get<Job>(`/api/canvas_site/provision/status?jobId=${jobId}`)
}

export function getCourseSections(canvasSiteId: number) {
  return utils.get<HasCanvasSite>(`/api/canvas_site/${canvasSiteId}/official_sections`, false)
}

export function getSections(
  adminActingAs: string,
  adminBySectionIds: number[],
  adminMode: string,
  currentSemester: string,
  isAdmin: boolean
) {
  let feedUrl = '/api/canvas_site/provision'
  if (isAdmin) {
    if (adminMode === 'actAs' && adminActingAs) {
      feedUrl = `/api/canvas_site/provision?adminActingAs=${adminActingAs}`
    } else if ((adminMode !== 'actAs') && adminBySectionIds) {
      feedUrl = `/api/canvas_site/provision?adminTermSlug=${currentSemester}`
      each(adminBySectionIds, sectionId => feedUrl += `&adminBySectionIds[]=${sectionId}`)
    }
  }
  return utils.get(feedUrl)
}

export function getArchivalStatuses() {
  return utils.get<any[]>('/api/canvas_site/archival_status')
}

export function updateArchivalStatusOptOut(canvasSiteId: number, optedOut: boolean) {
  return utils.post(`/api/canvas_site/${canvasSiteId}/archival_status/opt_out`, {optedOut})
}

export function getManageOfficialSections(redirectOnError?: boolean) {
  return utils.get<Record<string, CanvasSite[]>>('/api/canvas_site/manage_official_sections', redirectOnError)
}

export function updateSiteSections(
  canvasSiteId: string,
  sectionIdsToAdd: string[],
  sectionIdsToRemove: string[],
  sectionIdsToUpdate: string[]
) {
  return utils.post<HasJobStatus>(`/api/canvas_site/${canvasSiteId}/provision/sections`, {
    sectionIdsToAdd,
    sectionIdsToRemove,
    sectionIdsToUpdate
  })
}
