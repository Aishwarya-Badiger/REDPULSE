from flask import Blueprint, request, jsonify
from models import db, BloodInventory

inventory_bp = Blueprint("inventory", __name__)

@inventory_bp.route("/inventory", methods=["POST"])
def add_inventory():

    data = request.get_json()

    inventory = BloodInventory(
        blood_bank_id=data["blood_bank_id"],
        blood_group=data["blood_group"],
        units_available=data["units_available"]
    )

    db.session.add(inventory)
    db.session.commit()

    return jsonify({
        "message": "Inventory Added Successfully"
    }), 201


@inventory_bp.route("/inventory", methods=["GET"])
def get_inventory():

    inventories = BloodInventory.query.all()

    result = []

    for item in inventories:
        result.append({
        "id": item.id,
        "blood_bank_id": item.blood_bank_id,
        "blood_group": item.blood_group,
        "units": item.units
    })

    return jsonify(result)