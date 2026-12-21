from models import BloodBank, BloodInventory, Hospital

print("Cloud Service Loaded")


class CloudService:

    @staticmethod
    def get_network_status():

        hospitals = Hospital.query.count()
        blood_banks = BloodBank.query.count()
        inventory = BloodInventory.query.count()

        return {
            "connected_hospitals": hospitals,
            "connected_blood_banks": blood_banks,
            "inventory_records": inventory,
            "network_status": "ONLINE"
        }

    @staticmethod
    def get_live_inventory():

        inventory = BloodInventory.query.all()

        data = []

        for item in inventory:

            bank = BloodBank.query.get(item.blood_bank_id)

            data.append({
                "blood_bank": bank.name if bank else "Unknown",
                "blood_group": item.blood_group,
                "units": item.units
            })

        return data