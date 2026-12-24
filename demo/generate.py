"""Recreate the image-only synthetic PDF corpus. Run in the application image."""
import json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans"
normal = ImageFont.truetype(FONT + ".ttf",32)
heading = ImageFont.truetype(FONT + "-Bold.ttf",48)


def page(title,lines,offset):
    image = Image.new("RGB",(1400,1550),"#fcfcfa")
    draw = ImageDraw.Draw(image)
    draw.text((offset,84),title,font=heading,fill="#193439")
    draw.line((offset,168,1290,168),fill="#64797b",width=2)
    for i,line in enumerate(lines):
        y = 225+i*80
        draw.text((offset,y),line,font=normal,fill="#192b30")
        if line.endswith("████"):
            begin = offset + int(draw.textlength(line[:-4],font=normal))
            draw.rectangle((begin,y+4,begin+140,y+39),fill="#46494a")
    return image


def generate():
    dest = HERE / "corpus"
    dest.mkdir(exist_ok=True)
    for spec in json.loads((HERE/"source.json").read_text()):
        alt = spec["layout"] == 1
        labels = ["Vendor","Bill No","Order ref","Currency code","Amount due"] if alt else [
            "Supplier","Invoice number","Purchase order","Currency","Grand total"]
        values = ["Atlas Supply",spec["number"],spec["po"],"USD"]
        fields = [f"{key}: {value}" for key,value in zip(labels,values)]
        total = labels[4] + ": " + (spec["total"] or "████")
        table = ["SKU    Qty    Unit price"] + [f"{sku}    {qty}    {price}" for sku,qty,price in spec["items"]]
        if spec["layout"] == 2:
            pages = [page("INVOICE",fields,90),page("Invoice detail",table+[total],90)]
        else:
            body = [fields[1],fields[0],fields[3],fields[2],total]+table if alt else fields+table+[total]
            pages = [page("Statement of charges" if alt else "INVOICE",body,160 if alt else 90)]
        pages[0].save(dest/(spec["id"]+".pdf"),"PDF",save_all=True,append_images=pages[1:],
                      resolution=180,quality=92,title=spec["id"],creationDate="D:20250101000000Z",
                      modDate="D:20250101000000Z")


if __name__ == "__main__":
    generate()
