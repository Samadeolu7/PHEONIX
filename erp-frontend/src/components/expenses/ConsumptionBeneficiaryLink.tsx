import React from 'react';
import { EntityLink } from '../entities';

interface Props {
  beneficiaryType?: string | null;
  beneficiaryName: React.ReactNode;
  assetId?: number | null;
  employeeId?: number | null;
}

/** Beneficiary name that links to the asset / staff record when it is one. */
export const ConsumptionBeneficiaryLink: React.FC<Props> = ({
  beneficiaryType,
  beneficiaryName,
  assetId,
  employeeId,
}) => {
  if (beneficiaryType === 'asset' && assetId) {
    return <EntityLink type="asset" id={assetId} label={beneficiaryName} />;
  }
  if (beneficiaryType === 'employee' && employeeId) {
    return <EntityLink type="staff" id={employeeId} label={beneficiaryName} />;
  }
  return <>{beneficiaryName}</>;
};
