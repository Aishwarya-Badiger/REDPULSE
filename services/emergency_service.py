from models import BloodInventory, BloodBank, Donor, Hospital

class EmergencyService:

    @staticmethod
    def process_request(request):

        result = {
            "blood_bank_found": False,
            "donor_found": False,
            "hospital_found": False,
            "source": None,
            "details": None
        }

        # STEP 1 - Search Blood Banks
        inventory = BloodInventory.query.filter_by(
            blood_group=request.blood_group
        ).all()

        for item in inventory:
            if item.units >= request.units:
                bank = BloodBank.query.get(item.blood_bank_id)

                result["blood_bank_found"] = True
                result["source"] = "Blood Bank"
                result["details"] = bank.name

                return result

        # STEP 2 - Search Donors
        donors = Donor.query.filter_by(
            blood_group=request.blood_group,
            availability_status="available"
        ).all()

        if donors:
            result["donor_found"] = True
            result["source"] = "Donor"
            result["details"] = len(donors)

            return result

        # STEP 3 - Search Hospitals
        hospitals = Hospital.query.all()

        if hospitals:
            result["hospital_found"] = True
            result["source"] = "Hospital"
            result["details"] = hospitals[0].name

            return result

        return result