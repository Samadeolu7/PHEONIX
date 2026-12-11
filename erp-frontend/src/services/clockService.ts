import {
  AttendanceRecord,
  AttendanceResponse,
  ClockInRequest,
  ClockOutRequest,
  ClockInResponse,
  ClockOutResponse,
  BulkAttendanceRequest,
  BulkAttendanceResponse,
  MyClockStatus,
} from '../types/leaveBalance';
import { api } from './api';
import { localDateString } from '../utils/geolocation';

export const clockService = {
  // Attendance CRUD
  async getAttendance(params?: {
    staff?: number;
    date?: string;
    date__gte?: string;
    date__lte?: string;
    status?: string;
    page?: number;
    page_size?: number;
  }): Promise<AttendanceResponse> {
    const response = await api.get('/hr/attendance/', { params });
    return response;
  },

  async getAttendanceRecord(id: number): Promise<AttendanceRecord> {
    const response = await api.get(`/hr/attendance/${id}/`);
    return response;
  },

  // Clock In/Out
  async clockIn(data: ClockInRequest): Promise<ClockInResponse> {
    const response = await api.post('/hr/attendance/clock_in/', data);
    return response;
  },

  async clockOut(data: ClockOutRequest): Promise<ClockOutResponse> {
    const response = await api.post('/hr/attendance/clock_out/', data);
    return response;
  },

  // The signed-in staff member's own clock state
  async getMyStatus(): Promise<MyClockStatus> {
    return api.get('/hr/attendance/my-status/');
  },

  /** Audit only: log where the user is during office hours. Never affects attendance. */
  async locationPing(data: { latitude: number; longitude: number; accuracy?: number }) {
    return api.post('/hr/attendance/location-ping/', data);
  },

  /** Directors / admins: let one person off the location and install screens, or end it. */
  async setLocationExemption(data: {
    staff_id: number;
    exempt: boolean;
    until?: string | null;
    reason?: string;
  }): Promise<{ staff_id: number; location_exempt: StaffLocationExemption | null }> {
    return api.post('/hr/attendance/location-exemption/', data);
  },

  /** HR / directors: proposed weak-GPS clock-ins for a day. */
  async getWeakGps(params: { date?: string; status?: string } = {}): Promise<WeakGpsList> {
    const q = new URLSearchParams();
    if (params.date) q.set('date', params.date);
    if (params.status) q.set('status', params.status);
    const qs = q.toString();
    return api.get(`/hr/attendance/weak-gps/${qs ? `?${qs}` : ''}`);
  },

  /** Approve (clock them in at the proposed time) or reject one proposal. */
  async reviewWeakGps(data: {
    id: number;
    decision: 'approve' | 'reject';
    note?: string;
  }): Promise<WeakGpsClockIn> {
    return api.post('/hr/attendance/weak-gps-review/', data);
  },

  /** HR / directors: the day's office-hours location log. */
  async getLocationLog(params: { date?: string; branch?: number } = {}): Promise<StaffLocationLog> {
    const q = new URLSearchParams();
    if (params.date) q.set('date', params.date);
    if (params.branch) q.set('branch', String(params.branch));
    const qs = q.toString();
    return api.get(`/hr/attendance/location-log/${qs ? `?${qs}` : ''}`);
  },

  /**
   * HR / directors: street routes for the map's reading-to-reading legs.
   * Each chain's consecutive points are one leg each; a leg comes back null
   * when it couldn't be routed (the map then draws it straight).
   */
  async routeLocationLegs(
    chains: { id: string; points: [number, number][] }[]
  ): Promise<StaffLocationRoads> {
    return api.post('/hr/attendance/location-roads/', { chains });
  },

  /** Public holidays: nobody is marked absent for not clocking in on these. */
  async getPublicHolidays(year?: number): Promise<PublicHoliday[]> {
    return api.get(`/hr/attendance/public-holidays/${year ? `?year=${year}` : ''}`);
  },

  async addPublicHoliday(data: { date: string; name: string }): Promise<PublicHoliday> {
    return api.post('/hr/attendance/public-holidays/', data);
  },

  async deletePublicHoliday(id: number): Promise<void> {
    return api.delete(`/hr/attendance/public-holidays/${id}/`);
  },

  // Bulk attendance
  async bulkCreateAttendance(data: BulkAttendanceRequest): Promise<BulkAttendanceResponse> {
    const response = await api.post('/hr/attendance/bulk_create/', data);
    return response;
  },

  // Get current attendance status for a staff member
  async getCurrentAttendanceStatus(
    staffId: number,
    date?: string
  ): Promise<AttendanceRecord | null> {
    const targetDate = date || localDateString();
    const response = await api.get('/hr/attendance/', {
      params: {
        staff: staffId,
        date: targetDate,
        page_size: 1,
      },
    });
    return response.results && response.results.length > 0 ? response.results[0] : null;
  },
};

export interface StaffLocationReading {
  time: string;
  branch_name: string | null;
  latitude: string;
  longitude: string;
  accuracy_meters: number | null;
  distance_meters: number | null;
  in_office: boolean | null;
  /** Taken while offline and uploaded later. */
  sent_late?: boolean;
}

export interface StaffTrackingEventRow {
  time: string;
  event: string;
  label: string;
  /** What the phone reported, for location events. */
  detail?: string;
}

/** A stretch of office hours with no reading, and why. */
export interface StaffLocationGap {
  from: string;
  to: string;
  minutes: number;
  ongoing: boolean;
  reason: string;
  label: string;
  /** Closed Phoenix, logged out or blocked location. */
  intentional: boolean;
}

export interface StaffLocationRow {
  staff_id: number;
  staff_code: string | null;
  name: string;
  branch_name: string | null;
  clock_in: string | null;
  clock_out: string | null;
  readings_count: number;
  in_office_count: number;
  away_count: number;
  first_seen: string | null;
  last_seen: string | null;
  last_in_office: boolean | null;
  last_distance_meters: number | null;
  readings: StaffLocationReading[];
  events?: StaffTrackingEventRow[];
  gaps?: StaffLocationGap[];
  /** A director let them off the location / install screens (still active). */
  location_exempt?: StaffLocationExemption | null;
  /** Only on days older than the retention period, when the detail is gone. */
  summary?: StaffLocationDaySummary | null;
}

export interface StaffLocationDaySummary {
  in_office_minutes: number;
  away_minutes: number;
  offline_count: number;
  gaps_count: number;
  gap_minutes: number;
  intentional_gaps_count: number;
}

/** A branch office point, used to draw the office and clock-in radius on the map. */
export interface BranchMapPoint {
  id: number;
  name: string;
  latitude: string;
  longitude: string;
  attendance_radius_meters: number | null;
}

export interface StaffLocationLog {
  date: string;
  branch: { id: number; name: string } | null;
  office_hours: { start: string; end: string; now_within: boolean };
  staff: StaffLocationRow[];
  /** Branch office points in scope, for the map view. */
  branches?: BranchMapPoint[];
  /** True when the day is past the retention period and only summaries remain. */
  archived?: boolean;
  retention_days?: number;
}

/** Street routes for the map's legs (OSRM). */
export interface StaffLocationRoads {
  /** False when street routing is switched off on the server. */
  enabled: boolean;
  /** Where the routes came from, e.g. "OpenStreetMap routing". */
  provider: string;
  /** One entry per requested chain; one path (or null) per leg. */
  chains: { id: string; legs: ([number, number][] | null)[] }[];
}

/** A day off for the whole organisation; no one is marked absent on it. */
export interface PublicHoliday {
  id: number;
  date: string;
  name: string;
}

export interface StaffLocationExemption {
  /** Last day (YYYY-MM-DD); null = until removed. */
  until: string | null;
  reason: string;
  by: string | null;
}

/** A proposed clock-in for someone whose GPS was too weak, waiting for review. */
export interface WeakGpsClockIn {
  id: number;
  staff_id: number;
  name: string;
  branch_name: string | null;
  date: string;
  /** clock_in: weak GPS, from an hour of readings; clock_out: still clocked in when the day ended. */
  kind: 'clock_in' | 'clock_out';
  proposed_time: string;
  /** The run of readings that supports it (HH:MM). */
  from: string;
  to: string;
  minutes: number;
  readings_count: number;
  median_distance_meters: number | null;
  median_accuracy_meters: number | null;
  radius_meters: number | null;
  /** Their clock-in so far, if any (later than proposed). */
  current_clock_in: string | null;
  current_clock_out: string | null;
  /** Clock-out: first reading clearly away after the last one near the office. */
  seen_away_at: string | null;
  status: 'pending' | 'approved' | 'rejected';
  reviewed_by: string | null;
  review_note: string;
}

export interface WeakGpsList {
  date: string;
  min_minutes: number;
  items: WeakGpsClockIn[];
}
