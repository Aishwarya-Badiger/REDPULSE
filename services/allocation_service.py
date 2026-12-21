from models import BloodBank, BloodInventory


class AllocationService:

    @staticmethod
    def allocate_blood(blood_group, units_needed):

        inventories = BloodInventory.query.filter_by(
            blood_group=blood_group
        ).all()

        best_bank = None

        max_units = 0

        for inv in inventories:

            if inv.units >= units_needed:

                bank = BloodBank.query.get(inv.blood_bank_id)

                return {
                    "status": "AVAILABLE",
                    "blood_bank": bank.name,
                    "location": bank.location,
                    "units": inv.units
                }

            if inv.units > max_units:

                max_units = inv.units
                best_bank = BloodBank.query.get(inv.blood_bank_id)

        if best_bank:

            return {
                "status": "INSUFFICIENT",
                "blood_bank": best_bank.name,
                "location": best_bank.location,
                "available_units": max_units,
                "required_units": units_needed
            }

        return {
            "status": "NOT_AVAILABLE",
            "message": "No blood bank has this blood group."
        }