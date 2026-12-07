// src/services/branchService.ts
import { api } from './api';

export interface Branch {
  id: number;
  created_at: string;
  updated_at: string;
  is_deleted: boolean;
  name: string;
  code: string;
  address?: string;
  is_active: boolean;
  owner?: number | null;
  created_by?: number | null;
  /** GPS coordinates for attendance clock-in/out validation. Null = no geofence. */
  latitude?: number | string | null;
  longitude?: number | string | null;
  /** Allowed distance (meters) from latitude/longitude for clock-in/out. Ignored if latitude/longitude aren't set. */
  attendance_radius_meters?: number;
  /** A director asked staff at this branch to capture its office location; open until closed. */
  location_capture_open?: boolean;
  location_capture_requested_at?: string | null;
  /** Readings received for the open request. */
  location_readings_count?: number;
  location_captured_at?: string | null;
  location_captured_by_name?: string | null;
  /** Device-reported accuracy of the captured office location, in meters. */
  location_accuracy_meters?: number | null;
}

export interface LocationCaptureStatus {
  /** The signed-in user must record their branch's office location before using the app. */
  required: boolean;
  branch: { id: number; name: string } | null;
  max_accuracy_meters: number;
}

export interface BranchLocationReading {
  id: number;
  user_name: string;
  latitude: string;
  longitude: string;
  accuracy_meters: number;
  created_at: string;
  /** Distance from the branch's current office point, in meters. */
  distance_from_point_meters: number | null;
  is_current_point: boolean;
}

export interface BranchFilters {
  is_active?: boolean;
  search?: string;
  ordering?: string;
  page?: number;
}

export interface CreateBranchData {
  name: string;
  code: string;
  address?: string;
  is_active?: boolean;
  is_deleted?: boolean;
  owner?: number | null;
  created_by?: number | null;
  latitude?: number | string | null;
  longitude?: number | string | null;
  attendance_radius_meters?: number;
  /** Accuracy of a "use my current location" fix, recorded with the point. */
  location_accuracy_meters?: number | null;
}

export interface BranchOption {
  id: number;
  name: string;
  code: string;
  is_active: boolean;
}

export interface CloneConfigResult {
  success: boolean;
  message: string;
  source_branch: string;
  target_branch: string;
  created: Record<string, number>;
  skipped: Record<string, number>;
  errors: string[];
  dry_run: boolean;
}

export const branchService = {
  // Get all branches with filtering
  async getBranches(filters?: BranchFilters) {
    return api.get('/branches/', { params: filters });
  },

  // Get a single branch by ID
  async getBranch(id: number): Promise<Branch> {
    return api.get(`/branches/${id}/`);
  },

  // Create a new branch
  async createBranch(data: CreateBranchData): Promise<Branch> {
    return api.post('/branches/', data);
  },

  // Update an existing branch
  async updateBranch(id: number, data: Partial<CreateBranchData>): Promise<Branch> {
    return api.put(`/branches/${id}/`, data);
  },

  // Partially update a branch
  async patchBranch(id: number, data: Partial<CreateBranchData>): Promise<Branch> {
    return api.patch(`/branches/${id}/`, data);
  },

  /** Director/admin: open a capture request (staff at the branch must each send a reading), or close it. */
  async requestLocationCapture(id: number, close = false): Promise<Branch> {
    return api.post(`/branches/${id}/request-location-capture/`, close ? { close: true } : {});
  },

  /** Whether the signed-in user must record their branch's office location first. */
  async getLocationCaptureStatus(): Promise<LocationCaptureStatus> {
    return api.get('/branches/location-capture-status/');
  },

  /** Director/admin: readings sent for the open (or most recent) request. */
  async getLocationReadings(id: number): Promise<{
    request_open: boolean;
    request_started_at: string | null;
    readings: BranchLocationReading[];
    /** Staff of the branch (home or temporary grant) who haven't sent one yet. */
    still_to_send?: { id: number; name: string; temporary: boolean }[];
  }> {
    return api.get(`/branches/${id}/location-readings/`);
  },

  /** Director/admin: make a reading the branch's office point. */
  async chooseLocationReading(id: number, readingId: number): Promise<Branch> {
    return api.post(`/branches/${id}/use-location-reading/`, { reading_id: readingId });
  },

  /** Record the branch's office location from this device (staff there, while a request is open). */
  async captureLocation(
    id: number,
    position: { latitude: number; longitude: number; accuracy: number }
  ): Promise<Branch> {
    return api.post(`/branches/${id}/capture-location/`, position);
  },

  // Delete a branch
  async deleteBranch(id: number) {
    return api.delete(`/branches/${id}/`);
  },

  // Preview what a clone would do, without writing anything (dry_run: true)
  async cloneConfigPreview(
    sourceBranchId: number,
    targetBranchId: number
  ): Promise<CloneConfigResult> {
    return api.post('/branches/clone-config/', {
      source_branch_id: sourceBranchId,
      target_branch_id: targetBranchId,
      dry_run: true,
    });
  },

  // Clone configuration data from one branch to another
  async cloneConfig(sourceBranchId: number, targetBranchId: number): Promise<CloneConfigResult> {
    return api.post('/branches/clone-config/', {
      source_branch_id: sourceBranchId,
      target_branch_id: targetBranchId,
      dry_run: false,
    });
  },

  // List all branches as a flat array (for branch-switcher dropdown)
  async listBranches(): Promise<Branch[]> {
    const data = await this.getBranches({ is_active: true });
    if (Array.isArray(data)) return data;
    return (data as any)?.results ?? [];
  },

  // Get branches formatted for dropdown selection
  async getBranchOptions(filters?: { is_active?: boolean }): Promise<BranchOption[]> {
    try {
      const response = await this.getBranches({
        ...filters,
        is_active: filters?.is_active !== false, // Default to active branches only
      });

      // The API may answer with a plain list or a paginated { results } object.
      const branches: Branch[] = Array.isArray(response) ? response : (response?.results ?? []);
      return branches.map((branch: Branch) => ({
        id: branch.id,
        name: branch.name,
        code: branch.code,
        is_active: branch.is_active,
      }));
    } catch (error) {
      // Never invent branches: showing fake ones lets people pick, and post against, branches that don't exist.
      console.error('Error fetching branch options:', error);
      throw error;
    }
  },
};
