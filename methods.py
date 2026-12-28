"""Offline planning fields. These are not validated device parameter blocks."""
GROUPS={
'扫描与脉冲':[
('cv','循环伏安','ei el eh pn cl v si'),('lsv','线性扫描','ei ef v si'),
('scv','阶梯波伏安','ei ef si period'),('tafel','Tafel 扫描','ei ef v si'),
('dpv','差分脉冲伏安','ei ef si amp width period'),('npv','常规脉冲伏安','ei ef si width period'),
('dnpv','差分常规脉冲','ei ef si amp width period'),('swv','方波伏安','ei ef si amp freq'),
('acv','交流伏安','ei ef si amp freq'),('shacv','二次谐波交流','ei ef si amp freq'),
('ftacv','傅里叶交流伏安','ei ef v si amp freq'),('hmv','流体力学调制','ei ef si period')],
'计时与电解':[
('it','恒电位 i-t','ei duration dt charge'),('ca','计时电流','ei ef duration dt'),
('cc','计时电量','ei ef duration dt'),('be','控制电位电解','ei duration dt charge'),
('dpa','差分脉冲电流','ei ef width period duration'),('ddpa','双差分脉冲','ei ef e3 width period duration'),
('tpa','三脉冲电流','ei ef e3 width period duration'),('ipad','积分脉冲检测','steps duration'),
('step','多电位阶跃','steps dt'),('ssf','扫描与阶跃','ei ef v steps dt')],
'阻抗与噪声':[
('eis','交流阻抗','ei high low ppd amp'),('impt','阻抗随时间','ei freq amp duration dt'),
('impe','阻抗随电位','ei ef freq amp si'),('ocp','开路电位','duration dt'),
('ecn','电化学噪声','duration dt')],
'恒流与溶出':[
('cp','计时电位','current el eh duration dt'),('cpcr','电流扫描','current final duration dt'),
('istep','多电流阶跃','currents dt'),('psa','电位溶出','ei current duration dt')]}
FIELDS={
'ei':('初始电位 / V','0.2'),'ef':('终止电位 / V','0.7'),'el':('低电位 / V','0.0'),'eh':('高电位 / V','0.8'),
'pn':('起扫方向','p'),'cl':('扫描段数','4'),'v':('扫速 / mV s⁻¹','50'),'si':('电位间隔 / mV','1'),
'qt':('静置时间 / s','2'),'sens':('灵敏度 / A V⁻¹','1e-4'),'duration':('时长 / s','60'),'dt':('采样周期 / s','0.1'),
'charge':('电量限值 / C',''),'high':('高频 / Hz','100000'),'low':('低频 / Hz','0.1'),
'ppd':('点数 / 十倍频','10'),'amp':('振幅 / mV','5'),'freq':('频率 / Hz','10'),
'period':('周期 / s','0.5'),'width':('脉宽 / s','0.05'),'e3':('第三电位 / V','0.1'),
'steps':('电位 V : 秒','0.2:5,0.5:10'),'currents':('电流 mA : 秒','1:5,-1:5'),
'current':('电流 / mA','1'),'final':('终止电流 / mA','2')}
METHODS={k:(name,keys.split()+([] if k in ('ocp','eis','impt','impe','ecn','cp','cpcr','istep') else ['qt','sens']))
         for group in GROUPS.values() for k,name,keys in group}
CODES={'it':'i-t','eis':'IMP','ocp':'OCPT'}
