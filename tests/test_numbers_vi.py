import pytest

from numbers_vi import to_digits

CASES = [
    ("năm chục tỷ sau khi điều tra", "50 tỷ sau khi điều tra"),
    ("chín mươi sáu tỷ", "96 tỷ"),
    ("ba mươi mốt nghìn tỷ", "31 nghìn tỷ"),
    ("một triệu hai trăm nghìn", "1,2 triệu"),
    ("hai triệu ba trăm năm mươi nghìn", "2.350.000"),
    ("hai trăm năm mươi nghìn đồng", "250.000 đồng"),
    ("gần một nghìn bẩy trăm", "gần 1700"),
    ("một nghìn chín trăm tám mươi tư", "1984"),
    ("năm hai nghìn không trăm linh hai", "năm 2002"),
    ("năm hai nghìn không trăm hai mươi sáu", "năm 2026"),
    ("hai nghìn linh năm", "2005"),
    ("một trăm linh năm", "105"),
    ("năm hai nghìn hai hai", "năm 2022"),
    ("năm hai không hai hai", "năm 2022"),
    ("năm hai nghìn không trăm hai hai", "năm 2022"),
    ("một nghìn chín trăm sáu bảy", "1967"),
    ("nghị định số ba tám", "nghị định số ba tám"),
    ("năm hai không mười một", "năm 2011"),
    ("hai nghìn hai trăm người", "2200 người"),
    ("ngày hai mươi tháng năm năm hai nghìn không trăm hai mươi sáu", "ngày 20 tháng 5 năm 2026"),
    ("mùng bảy tháng chín", "mùng 7 tháng 9"),
    ("tháng tư năm ngoái", "tháng 4 năm ngoái"),
    ("sáu giờ ba mươi", "6 giờ 30"),
    ("bốn mươi lăm phần trăm", "45%"),
    ("năm mốt phần trăm", "51%"),
    ("hai mươi mốt phẩy năm độ", "21,5 độ"),
    ("tám mươi phẩy hai mươi ba", "80,23"),
    ("hai phẩy năm triệu", "2,5 triệu"),
    ("năm phẩy không năm phần trăm", "5,05%"),
    ("số không chín một hai ba bốn năm sáu bảy tám", "số 0912345678"),
    ("quận ba", "quận 3"),
    ("năm mười chín tuổi", "năm 19 tuổi"),
    ("mười năm sau", "10 năm sau"),
    ("khoảng năm mười năm", "khoảng 5 10 năm"),
    ("năm mười triệu", "5 10 triệu"),
    ("năm mười tuổi", "năm 10 tuổi"),
    ("tháng năm mười người", "tháng 5 10 người"),
    ("hai mươi năm trước", "20 năm trước"),
    ("mười lăm năm", "15 năm"),
    ("một viên kim cương", "một viên kim cương"),
    ("tôi không tin cô", "tôi không tin cô"),
    ("ba tôi năm nay", "ba tôi năm nay"),
    ("hai ba người", "hai ba người"),
    ("thứ tư tuần sau", "thứ tư tuần sau"),
    ("ngày một tăng", "ngày một tăng"),
    ("số năm kinh nghiệm", "số năm kinh nghiệm"),
    ("một tháng hai lần", "một tháng hai lần"),
    ("tháng năm nay", "tháng năm nay"),
    ("trăm năm", "trăm năm"),
    ("hàng nghìn người", "hàng nghìn người"),
    ("một triệu hai", "một triệu hai"),
    ("hai triệu rưỡi", "hai triệu rưỡi"),
    ("một là hội doanh nghiệp hai là hội kim hoàn", "một là hội doanh nghiệp hai là hội kim hoàn"),
]


@pytest.mark.parametrize("spoken, written", CASES)
def test_to_digits(spoken, written):
    assert to_digits(spoken) == written


def test_empty():
    assert to_digits("") == ""
