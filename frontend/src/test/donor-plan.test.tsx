import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { RedistributionPage } from '../pages/RedistributionPage';
import { api } from '../api/client';
import { useAuth } from '../context/AuthContext';
import type { User } from '../types/api';

vi.mock('../api/client', () => ({
  api: {
    getFacilities: vi.fn(),
    getMedicines: vi.fn(),
    getRecommendations: vi.fn(),
    generateDonorPlan: vi.fn(),
    generateRecommendation: vi.fn(),
    getRecommendationExplanation: vi.fn(),
    approveRecommendation: vi.fn(),
    rejectRecommendation: vi.fn(),
  },
}));

vi.mock('../context/AuthContext', () => ({ useAuth: vi.fn() }));

const admin: User = {
  id: 'usr-admin',
  email: 'admin@test.example',
  full_name: 'Admin User',
  is_active: true,
  created_at: '2026-01-01T00:00:00Z',
  role: { id: 'r-1', code: 'ADMINISTRATOR', name: 'Administrator' },
};

const facilities = [
  { id: 'fac-dest', code: 'DEST', name: 'Destination Hospital', transfer_eligible: true, is_active: true, created_at: '' },
  { id: 'fac-donor-1', code: 'D1', name: 'Expiring Donor', transfer_eligible: true, is_active: true, created_at: '' },
  { id: 'fac-donor-2', code: 'D2', name: 'Nearby Donor', transfer_eligible: true, is_active: true, created_at: '' },
];

const medicine = {
  id: 'med-1',
  code: 'M1',
  generic_name: 'Amoxicillin',
  strength: '500 mg',
  dosage_form: 'Capsule',
  unit_of_measure: 'capsules',
  is_active: true,
  created_at: '',
};

function planRecommendation(overrides: Record<string, unknown> = {}) {
  return {
    id: 'rec-1',
    source_facility_id: 'fac-donor-1',
    destination_facility_id: 'fac-dest',
    medicine_id: 'med-1',
    status: 'PENDING_REVIEW',
    planning_horizon_days: 14,
    source_surplus_units: 4,
    destination_shortage_units: 7,
    recommended_quantity: 4,
    source_inventory_before: 40,
    destination_inventory_before: 5,
    source_safety_stock: 10,
    destination_safety_stock: 10,
    source_projected_end_inventory: 26,
    destination_projected_end_inventory: -2,
    constraint_results: {
      rank: 1,
      reason: 'Selected by earliest expiring batch (2027-01-20, within 90 days).',
      distance_km: 12.3456,
      expiry_date_used: '2027-01-20',
      donor_margin_days: 3,
      donor_margin_units: 6,
      plan_surplus_units: 4,
      uncovered_shortage: 3,
      shortage_left_uncovered: 3,
      calculation_version: 'redistribution-1.3',
    },
    expires_at: '2027-01-03T00:00:00Z',
    created_by: 'usr-admin',
    created_at: '2027-01-02T00:00:00Z',
    updated_at: '2027-01-02T00:00:00Z',
    ...overrides,
  };
}

beforeEach(() => {
  cleanup();
  vi.resetAllMocks();
  vi.mocked(useAuth).mockReturnValue({ user: admin } as never);
  vi.mocked(api.getFacilities).mockResolvedValue({
    data: facilities,
    pagination: { page: 1, page_size: 50, total: facilities.length, total_pages: 1 },
  } as never);
  vi.mocked(api.getMedicines).mockResolvedValue({
    data: [medicine],
    pagination: { page: 1, page_size: 200, total: 1, total_pages: 1 },
  } as never);
  vi.mocked(api.getRecommendations).mockResolvedValue({
    data: [],
    pagination: { page: 1, page_size: 50, total: 0, total_pages: 1 },
  } as never);
});

afterEach(() => {
  cleanup();
});

describe('Redistribution donor plan', () => {
  it('makes Generate donor plan the main action and displays each donor detail', async () => {
    vi.mocked(api.generateDonorPlan).mockResolvedValue({
      destination_facility_id: 'fac-dest',
      medicine_id: 'med-1',
      planning_horizon_days: 14,
      destination_shortage_units: 7,
      covered_quantity: 4,
      uncovered_shortage: 3,
      shortage_left_uncovered: 3,
      calculation_version: 'redistribution-1.3',
      recommendations: [
        planRecommendation(),
        planRecommendation({
          id: 'rec-2',
          source_facility_id: 'fac-donor-2',
          source_surplus_units: 5,
          recommended_quantity: 3,
          constraint_results: {
            rank: 2,
            reason: 'Selected as nearest available donor (18.5000 km).',
            distance_km: 18.5,
            expiry_date_used: null,
            donor_margin_days: 3,
            donor_margin_units: 3,
            plan_surplus_units: 5,
            uncovered_shortage: 0,
            shortage_left_uncovered: 0,
            calculation_version: 'redistribution-1.3',
          },
        }),
      ],
    } as never);

    render(<RedistributionPage />);

    const mainAction = await screen.findByRole('button', { name: /generate donor plan/i });
    expect(mainAction).toBeInTheDocument();
    fireEvent.click(mainAction);

    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText(/destination facility/i), {
      target: { value: 'fac-dest' },
    });
    fireEvent.change(within(dialog).getByLabelText(/^medicine$/i), {
      target: { value: 'med-1' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: /generate donor plan/i }));

    await waitFor(() => {
      expect(api.generateDonorPlan).toHaveBeenCalledWith({
        destination_facility_id: 'fac-dest',
        medicine_id: 'med-1',
        planning_horizon_days: 14,
      });
    });

    const result = await screen.findByTestId('donor-plan-result');
    expect(within(result).getByText(/donor plan result/i)).toBeInTheDocument();
    expect(within(result).getByText('Expiring Donor')).toBeInTheDocument();
    expect(within(result).getByText('Nearby Donor')).toBeInTheDocument();
    expect(within(result).getByText(/4 units/i)).toBeInTheDocument();
    expect(within(result).getByText(/12\.35 km/i)).toBeInTheDocument();
    expect(within(result).getByText(/18\.50 km/i)).toBeInTheDocument();
    expect(
      within(result).getByText(/Selected by earliest expiring batch/i),
    ).toBeInTheDocument();
    expect(within(result).getByText(/Selected as nearest available donor/i)).toBeInTheDocument();
    expect(within(result).getAllByText(/uncovered.*3/i).length).toBeGreaterThan(0);
    expect(within(result).getAllByText(/margin:\s*3 days/i).length).toBeGreaterThan(0);
    expect(within(result).getByText(/6 units/i)).toBeInTheDocument();
  });
});
